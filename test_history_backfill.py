"""history_backfill.py: only free date-searchable routes, whole weeks only (no network, no collection)."""
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import history_backfill as H


class Routes(unittest.TestCase):
    def test_only_free_routes_that_search_by_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.json"
            path.write_text(json.dumps({
                "S09-a": {"mode": "bluesky_search"}, "S13-tt": {"mode": "tikhub_tiktok"},
                "D05-brave": {"mode": "brave_web"},
                "D13-bing": {"mode": "bing_news"}, "S20-apify": {"mode": "openalex", "token_env": "BC53_APIFY_TOKEN"},
            }), encoding="utf-8")
            self.assertEqual(H.free_routes(path), ["D05-brave", "S09-a"])

    def test_real_registry_has_no_paid_route(self):
        import collect
        registry = json.loads((H.ROOT / "sources.json").read_text(encoding="utf-8-sig"))
        for key in H.free_routes():
            self.assertNotIn(registry[key]["mode"], H.EXCLUDED_MODES)
            self.assertFalse(registry[key]["mode"].startswith("apify_"))
            self.assertIn(registry[key]["mode"], collect.HISTORY_MODES)


class Weeks(unittest.TestCase):
    def test_weeks_run_monday_to_monday(self):
        weeks = list(H.mondays(date(2025, 12, 29), date(2026, 1, 12)))
        self.assertEqual(weeks, [date(2025, 12, 29), date(2026, 1, 5), date(2026, 1, 12)])
        self.assertEqual(H.stem(date(2025, 12, 29)), "items-2025-12-29_2026-01-04")
        with self.assertRaises(ValueError):
            list(H.mondays(date(2026, 1, 1), date(2026, 1, 12)))


if __name__ == "__main__":
    unittest.main()
