"""Phase 3: raw tier (capture, redaction, replay, retention) and host-grouped parallel runs."""
import tempfile
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path

import raw_store
from collect import host_key


class RawStoreTest(unittest.TestCase):
    def test_secrets_are_redacted_and_dates_ignored_for_matching(self):
        self.assertEqual(raw_store.redact("https://api.x/s?q=a&key=SECRET&access_token=T"),
                         "https://api.x/s?q=a&key=REDACTED&access_token=REDACTED")
        self.assertEqual(raw_store.match_key("https://api.bsky.app/s?q=x&since=2026-11-15T04:39:02.123Z"),
                         raw_store.match_key("https://api.bsky.app/s?q=x&since=2026-11-16T09:00:00Z"))
        self.assertNotEqual(raw_store.match_key("https://a/s?q=x"), raw_store.match_key("https://a/s?q=y"))

    def test_capture_then_replay_only_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw_store.begin("R1", tmp)
            raw_store.observe("https://feed.example/rss?key=abc", "<rss/>")
            raw_store.enrich_phase()
            raw_store.observe("https://news.example/article", "<html>article</html>")  # not kept
            self.assertEqual(raw_store.end(), 1)
            files = list(Path(tmp).glob("*/R1.jsonl.gz"))
            self.assertEqual(len(files), 1)
            raw_store.begin("R1", tmp, replay=files[0].parent.name)
            self.assertEqual(raw_store.replayed("https://feed.example/rss?key=other"), "<rss/>")
            with self.assertRaises(raw_store.ReplayMiss):
                raw_store.replayed("https://feed.example/other")
            self.assertEqual(raw_store.end(), 0)  # a replay writes nothing
            self.assertIsNone(raw_store.replayed("https://feed.example/rss"))  # not replaying any more

    def test_capture_is_per_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw_store.begin("MAIN", tmp)
            seen = []
            worker = threading.Thread(target=lambda: (raw_store.observe("https://x/y", "body"), seen.append(raw_store.end())))
            worker.start()
            worker.join()
            self.assertEqual(seen, [0])  # the other thread had no route open
            self.assertEqual(raw_store.end(), 0)

    def test_purge_keeps_28_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            today = date(2026, 12, 31)
            for days in (0, 28, 29, 40):
                (Path(tmp) / (today - timedelta(days=days)).isoformat()).mkdir()
            self.assertEqual(raw_store.purge(tmp, today), 2)
            self.assertEqual(len(list(Path(tmp).iterdir())), 2)


class HostKeyTest(unittest.TestCase):
    def test_routes_of_one_server_share_a_key(self):
        self.assertEqual(host_key({"mode": "bing_news"}), host_key({"mode": "bing_news", "market": "JP"}))
        self.assertEqual(host_key({"mode": "rss", "url": "https://suckhoe.vnexpress.net/rss"}), "vnexpress.net")
        self.assertEqual(host_key({"mode": "rss", "url": "https://www.bbc.co.uk/feed"}), "bbc.co.uk")
        self.assertEqual(host_key({"mode": "mastodon_tag", "instance": "mastodon.nz"}), "mastodon.nz")
        self.assertEqual(host_key({"mode": "web", "url": "https://a.vn", "transport": "playwright"}), "playwright")


if __name__ == "__main__":
    unittest.main()


class NoWayback(unittest.TestCase):
    """19/11/2026: Wayback is removed; historical runs never touch the web baseline pages."""

    def test_historical_run_never_touches_baseline_pages(self):
        import json
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            registry = Path(tmp) / "sources.json"
            registry.write_text(json.dumps({"W-test": {"mode": "web", "kind": "baseline", "access": "public_unreviewed",
                                                       "url": "https://example.invalid/page", "scope": "confinement"}}),
                                encoding="utf-8")
            done = subprocess.run([sys.executable, "-X", "utf8", "-B", str(root / "src" / "collect.py"), "run", "--registry", str(registry),
                                   "--data-dir", str(Path(tmp) / "store"), "--historical-from", "2026-03-01",
                                   "--historical-through", "2026-03-07"], capture_output=True, text=True, encoding="utf-8",
                                  timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr[-300:])
            self.assertNotIn("W-test", done.stdout)
