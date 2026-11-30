"""Keep YouTube Data API data within the 30-day storage rule of the YouTube API Services Developer Policies.

The policies allow storing API data (titles, descriptions, comments) for at most 30 days unless it is refreshed:
"refresh or delete". https://developers.google.com/youtube/terms/developer-policies (section III.E.4)
Weekly run (run_weekly.ps1, before the export):
  1. Records seen through a YouTube API route (mode youtube_search) whose last API sighting is 21 days old or more
     are refreshed with videos.list / comments.list (1 quota unit per 50 ids; the free quota is 10,000 a day).
     A weekly cadence therefore refreshes every record before it is 28 days old.
       still available -> stored title/text updated, sighting time reset
       gone or private -> the record is deleted from the store (items, revisions, sightings)
  2. Weekly snapshot files older than 30 days lose their YouTube API records (the manifest notes it).
  3. Weekly database backups are kept 4 weeks (run_weekly.ps1), daily ones 7 days, so no backup outlives 30 days.
yt-dlp routes (youtube_ytdlp) do not use the API and are not covered by these policies.
"""
import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
API_MODES = {"youtube_search"}
REFRESH_AFTER = timedelta(days=21)
SNAPSHOT_LIMIT = timedelta(days=30)


def _time(value):
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def due(db, api_routes, now):
    """{url: payload} for records whose newest API sighting is REFRESH_AFTER old or older."""
    if not api_routes:
        return {}
    marks = ",".join("?" * len(api_routes))
    rows = db.execute(f"SELECT url, max(last_seen_at) FROM sightings WHERE source_id IN ({marks}) GROUP BY url",
                      sorted(api_routes)).fetchall()
    old = [url for url, seen in rows if now - _time(seen) >= REFRESH_AFTER]
    out = {}
    for url in old:
        payload = db.execute("SELECT payload FROM revisions WHERE url=? ORDER BY id DESC LIMIT 1", (url,)).fetchone()
        if payload:
            out[url] = json.loads(payload[0])
    return out


def lookup(fetch, key, kind, ids):
    """{id: (title, text)} for the ids YouTube still serves."""
    found = {}
    endpoint = "videos" if kind == "post" else "comments"
    for start in range(0, len(ids), 50):
        query = urlencode({"part": "snippet", "id": ",".join(ids[start:start + 50]), "maxResults": 50})
        data = json.loads(fetch(f"https://www.googleapis.com/youtube/v3/{endpoint}?{query}",
                                headers={"X-Goog-Api-Key": key}))
        for item in data.get("items", []):
            snippet = item.get("snippet", {})
            text = snippet.get("description") if kind == "post" else (snippet.get("textOriginal") or snippet.get("textDisplay"))
            found[item.get("id")] = (snippet.get("title"), " ".join((text or "").split())[:2000])
    return found


def refresh(db, api_routes, key, fetch, now):
    records = due(db, api_routes, now)
    stats = dict(due=len(records), refreshed=0, deleted=0)
    for kind in ("post", "comment"):
        group = {r["native_id"]: url for url, r in records.items() if r.get("kind") == kind and r.get("native_id")}
        if not group:
            continue
        alive = lookup(fetch, key, kind, sorted(group))
        stamp = now.isoformat(timespec="seconds")
        with db:
            for native_id, url in group.items():
                if native_id in alive:
                    title, text = alive[native_id]
                    payload = dict(records[url])
                    if kind == "post" and title:
                        payload["title"] = title
                    if text:
                        payload.update(evidence_excerpt=text, text_scope="full")
                    if payload != records[url]:
                        text_payload = json.dumps(payload, ensure_ascii=False, sort_keys=True)
                        db.execute("INSERT INTO revisions(url,payload,observed_at) VALUES (?,?,?)", (url, text_payload, stamp))
                        db.execute("UPDATE items SET last_hash=?, observed_at=? WHERE url=?",
                                   (hashlib.sha256(text_payload.encode()).hexdigest(), stamp, url))
                    marks = ",".join("?" * len(api_routes))
                    db.execute(f"UPDATE sightings SET last_seen_at=? WHERE url=? AND source_id IN ({marks})",
                               (stamp, url, *sorted(api_routes)))
                    stats["refreshed"] += 1
                else:
                    for table in ("sightings", "revisions", "items"):
                        db.execute(f"DELETE FROM {table} WHERE url=?", (url,))
                    stats["deleted"] += 1
    return stats


def strip_snapshots(weekly_dir, api_routes, now):
    """Remove YouTube API records from weekly snapshot files taken more than 30 days ago."""
    stripped = 0
    for manifest_path in sorted(weekly_dir.glob("*.manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("youtube_api_removed_at") or now - _time(manifest["snapshot_at"]) < SNAPSHOT_LIMIT:
            continue
        stem = manifest_path.name.removesuffix(".manifest.json")
        for path in (weekly_dir / f"{stem}.jsonl", weekly_dir / f"{stem}.research-extra.jsonl"):
            if not path.exists():
                continue
            lines = [line for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]
            keep = [line for line in lines if line.strip() and not (
                set(json.loads(line).get("source_ids") or []) & api_routes or json.loads(line).get("api_source"))]
            stripped += len(lines) - len(keep)
            path.write_text("".join(line + "\n" for line in keep), encoding="utf-8")
        manifest["youtube_api_removed_at"] = now.isoformat(timespec="seconds")
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return stripped


def main():
    import os
    import collect  # loads BC53_* names from .env
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    registry = json.loads((ROOT / "sources.json").read_text(encoding="utf-8-sig"))
    api_routes = {key for key, entry in registry.items() if entry.get("mode") in API_MODES}
    now = datetime.now(timezone.utc)
    key = os.environ.get("BC53_YOUTUBE_KEY", "").strip()
    db = sqlite3.connect(args.data_dir / "collection.sqlite3")
    try:
        if key:
            stats = refresh(db, api_routes, key, lambda url, headers: collect.get(url, headers=headers, timeout=30), now)
        else:
            # Without a key nothing can be refreshed, so everything due is deleted.
            records = due(db, api_routes, now)
            with db:
                for url in records:
                    for table in ("sightings", "revisions", "items"):
                        db.execute(f"DELETE FROM {table} WHERE url=?", (url,))
            stats = dict(due=len(records), refreshed=0, deleted=len(records))
    finally:
        db.close()
    stats["snapshot_records_removed"] = strip_snapshots(args.data_dir / "weekly", api_routes, now)
    print("youtube_retention", stats)


if __name__ == "__main__":
    main()
