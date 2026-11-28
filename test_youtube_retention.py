import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from collect import connect, save
from youtube_retention import refresh, strip_snapshots

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def seen(db, url, days):
    db.execute("UPDATE sightings SET last_seen_at=? WHERE url=?", ((NOW - timedelta(days=days)).isoformat(), url))


class YoutubeRetentionTest(unittest.TestCase):
    def test_refresh_updates_live_records_and_deletes_gone_ones(self):
        db = connect(":memory:")
        save(db, "S06-youtube-vi-conf", "confinement", [
            dict(url="https://www.youtube.com/watch?v=AAAAAAAAAAA", title="Old", kind="post", native_id="AAAAAAAAAAA"),
            dict(url="https://www.youtube.com/watch?v=BBBBBBBBBBB", title="Gone", kind="post", native_id="BBBBBBBBBBB"),
            dict(url="https://www.youtube.com/watch?v=CCCCCCCCCCC", title="Fresh", kind="post", native_id="CCCCCCCCCCC")])
        seen(db, "https://www.youtube.com/watch?v=AAAAAAAAAAA", 22)
        seen(db, "https://www.youtube.com/watch?v=BBBBBBBBBBB", 25)
        seen(db, "https://www.youtube.com/watch?v=CCCCCCCCCCC", 3)
        calls = []

        def fetch(url, headers):
            calls.append(url)
            self.assertEqual(headers["X-Goog-Api-Key"], "k")
            return json.dumps({"items": [{"id": "AAAAAAAAAAA", "snippet": {"title": "New title", "description": "ở cữ"}}]})

        stats = refresh(db, {"S06-youtube-vi-conf"}, "k", fetch, NOW)
        self.assertEqual(stats, dict(due=2, refreshed=1, deleted=1))
        self.assertEqual(len(calls), 1)  # one batched videos.list call
        urls = {u for (u,) in db.execute("SELECT url FROM items")}
        self.assertNotIn("https://www.youtube.com/watch?v=BBBBBBBBBBB", urls)
        payload = json.loads(db.execute("SELECT payload FROM revisions WHERE url=? ORDER BY id DESC",
                                        ("https://www.youtube.com/watch?v=AAAAAAAAAAA",)).fetchone()[0])
        self.assertEqual((payload["title"], payload["evidence_excerpt"]), ("New title", "ở cữ"))
        last = db.execute("SELECT last_seen_at FROM sightings WHERE url=?", ("https://www.youtube.com/watch?v=AAAAAAAAAAA",)).fetchone()[0]
        self.assertEqual(last, NOW.isoformat(timespec="seconds"))

    def test_old_snapshots_lose_api_records_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            weekly = Path(tmp)
            (weekly / "items-a.jsonl").write_text(
                json.dumps(dict(url="y", source_ids=["S06-youtube-vi-conf"])) + "\n" + json.dumps(dict(url="n", source_ids=["RSS-x"])) + "\n",
                encoding="utf-8")
            (weekly / "items-a.manifest.json").write_text(json.dumps(dict(snapshot_at=(NOW - timedelta(days=31)).isoformat())), encoding="utf-8")
            self.assertEqual(strip_snapshots(weekly, {"S06-youtube-vi-conf"}, NOW), 1)
            self.assertEqual([json.loads(l)["url"] for l in (weekly / "items-a.jsonl").read_text(encoding="utf-8").splitlines()], ["n"])
            self.assertEqual(strip_snapshots(weekly, {"S06-youtube-vi-conf"}, NOW), 0)


if __name__ == "__main__":
    unittest.main()
