"""Read-only summary of the most recent collector run per configured route."""
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from collect import source_enabled


ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
GROUPS = ("newsletter_website", "web_crawl", "search", "social_community")


def main():
    registry = json.loads((ROOT / "sources.json").read_text(encoding="utf-8-sig"))
    rows = [json.loads(line) for line in (ROOT / "data/items.jsonl").read_text(encoding="utf-8").split("\n") if line.strip()]
    urls = set()
    for row in rows:
        if row["url"] in urls:
            raise ValueError("duplicate canonical URL in export")
        urls.add(row["url"])
        if not row["group"] or not set(row["group"]).issubset(GROUPS):
            raise ValueError("export row without a valid group")
    with closing(sqlite3.connect((ROOT / "data/collection.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        latest = {row[0]: row[1:] for row in db.execute(
            "SELECT source_id,status,found,added,changed,detail FROM runs "
            "WHERE id IN (SELECT MAX(id) FROM runs GROUP BY source_id)"
        )}
    print(f"Export: {len(rows)} unique URLs")
    print("| Group | Routes | Active | OK | Error | No recent run | Export records |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for group in GROUPS:
        routes = {key: entry for key, entry in registry.items() if entry.get("source_group") == group}
        active = [key for key, entry in routes.items() if source_enabled(entry)]
        statuses = Counter(latest.get(key, ("unrun",))[0] for key in active)
        good, errors = statuses["ok"], statuses["error"]
        records = sum(group in row["group"] for row in rows)
        print(f"| {group} | {len(routes)} | {len(active)} | {good} | {errors} | "
              f"{len(active) - good - errors} | {records} |")
    print()
    for key, entry in registry.items():
        if source_enabled(entry) and latest.get(key, ("unrun",))[0] == "error":
            print(f"- {key}: {latest[key][-1]}")
    print("Social records by kind:", dict(Counter(row["kind"] for row in rows if "social_community" in row["group"])))
    print("Vietnamese-query social records:", sum(
        "social_community" in row["group"] and
        any(origin.get("query_language") == "vi" for origin in row["source_provenance"])
        for row in rows
    ))


if __name__ == "__main__":
    main()
