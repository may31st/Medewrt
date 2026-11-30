"""Source portfolio: keep, filter, fix or retire each route from measured value, not from impressions.

Input: data/route_health.json (route_health.py), the run log and the store. One decision per enabled route:

  keep        brings on-topic records (at least 1 "high", or 3 relevant ones only this route found)
  filter      a general feed (RSS, page, news search, newsletter) with >= 10 records and < 30% on topic:
              a topic gate (`min_relevance: medium`) is set, so off-topic rows are no longer stored
  fix_query   a social/video search with >= 10 records and < 30% on topic: the query needs rewording
              (a gate would only hide the problem; a person or Claude should rewrite the query)
  retire      no relevant record and dormant/failing, with at least 28 days of attempts: `access` becomes
              "retired" (reason and date recorded); collect.py no longer runs it; reversible by hand
  external    failing for an outside reason (payment 402, rate limit 429, robots crawl-delay): not the route's fault
  watch       too little evidence yet (< 14 days or < 3 attempts), or nothing above applies

`--apply` (used by run_weekly.ps1) writes only the two safe, reversible changes: the topic gate for "filter" and
"retired" for "retire". Every change is logged in data/portfolio_changes.jsonl and in the weekly report.
"""
import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
GATEABLE = {"rss", "web", "bing_news", "gdelt_doc", "newsletter_imap", "brave_web", "naver_news"}
QUERY_SOCIAL = {"youtube_ytdlp", "youtube_search", "tikhub_tiktok", "bluesky_search", "mastodon_tag", "bilibili_search",
                "reddit_arctic", "x_recent", "threads_search", "apify_tiktok", "apify_facebook", "apify_xhs", "apify_instagram", "apify_threads", "apify_naver", "apify_naver_place", "omkar_tiktok_comments"}
MIN_ITEMS, NOISY, RETIRE_DAYS, EARLY_DAYS = 10, 0.3, 28, 14
EXTERNAL = ("402", "429", "crawl-delay", "Payment Required", "Too Many Requests")


def _time(value):
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def decide(key, route, entry, first_attempt, last_detail, now):
    """(decision, reason) for one route."""
    if route["state"] == "disabled" or entry.get("access") == "retired":
        return None, None
    days = (now - _time(first_attempt)).days if first_attempt else 0
    items, relevant, rate = route["items"], route["relevant_items"], route["relevance_rate"]
    if route["state"] in {"failing", "erroring"} and any(mark in (last_detail or "") for mark in EXTERNAL):
        return "external", f"lỗi bên ngoài: {(last_detail or '')[:80]}"
    if items >= MIN_ITEMS and rate is not None and rate < NOISY:
        if entry.get("mode") in GATEABLE and entry.get("kind") != "baseline":
            if entry.get("min_relevance"):
                return "keep", f"đã có cổng lọc ({entry['min_relevance']}); trước đó {rate:.0%} liên quan"
            return "filter", f"{items} bản ghi, chỉ {rate:.0%} liên quan"
        if entry.get("mode") in QUERY_SOCIAL:
            fixed = entry.get("query_fixed_at")
            if fixed and (now - _time(fixed)).days < RETIRE_DAYS:
                return "watch", f"đã sửa truy vấn ngày {fixed}; số cũ {rate:.0%} liên quan còn trong kho"
            return "fix_query", f"{items} bản ghi, chỉ {rate:.0%} liên quan: truy vấn cần sửa"
    if route["high_items"] >= 1 or route["unique_items"] >= 3 and relevant >= 3:
        return "keep", f"{route['high_items']} bản ghi high, {route['unique_items']} chỉ tuyến này có"
    if days >= RETIRE_DAYS and relevant == 0 and (route["state"] in {"dormant", "failing"} or route["attempts"] >= 4):
        return "retire", f"{days} ngày, {route['attempts']} lần thử, không có bản ghi liên quan"
    if days < EARLY_DAYS or route["attempts"] < 3:
        return "watch", f"mới {days} ngày / {route['attempts']} lần thử"
    return "watch", f"{relevant} bản ghi liên quan, chưa đủ để quyết định"


def concentration(items_path, registry):
    """Share of all 'high' records that only one collection mode found (what is lost if that mode breaks)."""
    rows = [json.loads(line) for line in items_path.read_text(encoding="utf-8").split("\n") if line.strip()]
    high = [r for r in rows if r.get("relevance_hint") == "high"]
    only = Counter()
    for row in high:
        modes = {registry.get(s, {}).get("mode", "?") for s in row.get("source_ids") or []}
        if len(modes) == 1:
            only[next(iter(modes))] += 1
    return len(high), only


def main():
    import sqlite3
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--registry", type=Path, default=ROOT / "sources.json")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    raw = args.registry.read_bytes().decode("utf-8")
    registry = json.loads(raw)
    health = json.loads((args.data_dir / "route_health.json").read_text(encoding="utf-8"))["routes"]
    db = sqlite3.connect(args.data_dir / "collection.sqlite3")
    first = dict(db.execute("SELECT source_id, min(observed_at) FROM runs WHERE status IN ('ok','error') GROUP BY 1"))
    last_detail = dict(db.execute("SELECT source_id, detail FROM runs r WHERE id=(SELECT max(id) FROM runs "
                                  "WHERE source_id=r.source_id AND status IN ('ok','error'))"))
    db.close()
    decisions = {}
    for key, route in health.items():
        if key in registry:
            decision, reason = decide(key, route, registry[key], first.get(key), last_detail.get(key), now)
            if decision:
                decisions[key] = (decision, reason)
    changes = []
    if args.apply:
        for key, (decision, reason) in decisions.items():
            entry = registry[key]
            if decision == "filter":
                entry["min_relevance"] = "medium"
                changes.append(dict(route=key, change="min_relevance=medium", reason=reason))
            elif decision == "retire":
                changes.append(dict(route=key, change=f"access {entry.get('access')} -> retired", reason=reason))
                entry.update(access_before_retire=entry.get("access"), access="retired",
                             retired_at=now.date().isoformat(), retired_reason=reason)
        if changes:
            text = json.dumps(registry, ensure_ascii=False, indent=2) + "\n"
            args.registry.write_bytes((text.replace("\n", "\r\n") if "\r\n" in raw else text).encode("utf-8"))
            with (args.data_dir / "portfolio_changes.jsonl").open("a", encoding="utf-8") as log:
                for change in changes:
                    log.write(json.dumps(dict(change, at=now.isoformat(timespec="seconds")), ensure_ascii=False) + "\n")
    total_high, only = concentration(args.data_dir / "items.jsonl", registry)
    counts = Counter(decision for decision, _ in decisions.values())
    lines = [f"# Danh mục nguồn · {now.date()}", "",
             "Quyết định tính từ `data/route_health.json`, bảng `runs` và kho. Quy tắc trong `portfolio.py`.", "",
             "| Quyết định | Số tuyến |", "|---|---:|"]
    lines += [f"| {name} | {counts.get(name, 0)} |" for name in ("keep", "filter", "fix_query", "retire", "external", "watch")]
    lines += ["", "## Thay đổi đã áp dụng" if args.apply else "## Thay đổi sẽ áp dụng với --apply", ""]
    applied = changes if args.apply else [dict(route=k, change="min_relevance=medium" if d == "filter" else "access -> retired",
                                               reason=r) for k, (d, r) in decisions.items() if d in {"filter", "retire"}]
    lines += [f"- `{c['route']}`: {c['change']} ({c['reason']})" for c in applied] or ["- Không có"]
    for name, title in (("fix_query", "Truy vấn cần sửa"), ("external", "Lỗi bên ngoài (không phải lỗi tuyến)")):
        rows = sorted((k, r) for k, (d, r) in decisions.items() if d == name)
        if rows:
            lines += ["", f"## {title}", ""] + [f"- `{k}`: {r}" for k, r in rows]
    lines += ["", "## Mức phụ thuộc theo kiểu thu",
              "", f"Tỉ lệ bản ghi high chỉ một kiểu thu tìm được, trên tổng {total_high} bản ghi high. "
                  "Kiểu thu đó hỏng là mất phần này.", "", "| Kiểu thu | Bản ghi high chỉ nó có | Tỉ lệ |", "|---|---:|---:|"]
    lines += [f"| {mode} | {n} | {n / total_high:.0%} |" for mode, n in only.most_common(12)] if total_high else []
    out = args.data_dir / "reports" / f"portfolio-{now.date()}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(dict(counts), "applied" if args.apply else "dry-run", len(changes) if args.apply else len(applied), "->", out)


if __name__ == "__main__":
    main()
