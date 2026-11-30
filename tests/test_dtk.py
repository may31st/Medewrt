import json
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from extra_sources import collect_extra


class DtkTest(unittest.TestCase):
    def test_bilibili_stores_only_recent_matching_metadata_and_comment_link(self):
        stamp = datetime.now(timezone.utc).isoformat()
        calls = []
        def fetch(url, headers):
            self.assertEqual(headers["X-API-Key"], "fixture")
            parsed = urlsplit(url)
            self.assertEqual(parsed.netloc, "127.0.0.1:8766")
            args = parse_qs(parsed.query)
            calls.append(parsed.path)
            if parsed.path.endswith("/search/posts"):
                self.assertEqual(args["keyword"], ["坐月子"])
                rows = [
                    {"content_id": "BV1xx411c7mD", "title": "坐月子", "created_at": stamp,
                     "description": "discard this"},
                    {"content_id": "BV1xx411c7mE", "title": "Unrelated", "created_at": stamp},
                ]
            else:
                self.assertEqual(args["aweme_id"], ["BV1xx411c7mD"])
                rows = [{"comment_id": "123", "content_id": "BV1xx411c7mD",
                         "created_at": stamp, "text": "discard this", "digg_count": 2}]
            return json.dumps({"success": True, "data": {"items": rows}})
        rows = collect_extra(dict(mode="dtk_bilibili", scope="confinement", query_language="zh"),
                             14, 10, fetch, {"BC53_DTK_API_KEY": "fixture"})
        self.assertEqual([r["kind"] for r in rows], ["post", "comment"])
        self.assertEqual(rows[1]["parent_native_id"], rows[0]["native_id"])
        self.assertNotIn("discard this", repr(rows))
        self.assertEqual(len(calls), 2)
