import json
import unittest
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from extra_sources import collect_extra


class FreeSocialTest(unittest.TestCase):
    def test_youtube_feed_keeps_only_recent_relevant_videos_and_canonical_ids(self):
        channel_id = "UCXKpiBVhyxUW9fUnuP2WSRA"
        now = datetime.now(timezone.utc)
        rows = [
            ("abcDEF12345", "Postpartum support group", now),
            ("abcDEF54321", "An unrelated announcement", now),
            ("abcDEF11111", "Postpartum support group", now - timedelta(days=30)),
        ]
        entries = "".join(
            f"<entry><yt:videoId>{video}</yt:videoId><yt:channelId>{channel_id}</yt:channelId>"
            f"<title>{title}</title><published>{published.isoformat()}</published></entry>"
            for video, title, published in rows
        )
        def fetch(url):
            parsed = urlsplit(url)
            self.assertEqual(parsed.netloc, "www.youtube.com")
            self.assertEqual(parsed.path, "/feeds/videos.xml")
            self.assertEqual(parse_qs(parsed.query), {"channel_id": [channel_id]})
            return (f'<feed xmlns="http://www.w3.org/2005/Atom" '
                    f'xmlns:yt="http://www.youtube.com/xml/schemas/2015">{entries}</feed>')
        source = dict(mode="youtube_feed", scope="postpartum_care", channel_id=channel_id,
                      keywords=["postpartum support"])
        result = collect_extra(source, 14, 5, fetch, {})
        self.assertEqual([item["url"] for item in result],
                         ["https://www.youtube.com/watch?v=abcDEF12345"])
        self.assertEqual(result[0]["native_id"], "abcDEF12345")

    def test_threads_search_keeps_only_public_links_and_uses_bearer_header(self):
        source = dict(mode="threads_search", scope="confinement", query_language="vi")
        now = datetime.now(timezone.utc).isoformat()
        def fetch(url, headers):
            parsed = urlsplit(url)
            self.assertEqual(parsed.netloc, "graph.threads.net")
            self.assertTrue(parsed.path.endswith("/keyword_search"))
            self.assertEqual(parse_qs(parsed.query)["q"], ["ở cữ"])
            self.assertNotIn("access_token", parse_qs(parsed.query))
            self.assertEqual(headers["Authorization"], "Bearer fixture")
            return json.dumps({"data": [
                {"id": "123", "permalink": "https://www.threads.com/@demo/post/AbC?x=1",
                 "timestamp": now, "text": "fixture private text"},
                {"id": "456", "permalink": "https://threads.com.example.org/@demo/post/AbD",
                 "timestamp": now},
            ]})
        result = collect_extra(source, 14, 5, fetch, {"BC53_THREADS_TOKEN": "fixture"})
        self.assertEqual([item["url"] for item in result],
                         ["https://www.threads.com/@demo/post/AbC"])
        self.assertNotIn("fixture private text", repr(result))

    def test_threads_requires_token_before_network(self):
        def fetch(*args, **kwargs):
            self.fail("network attempted without token")
        with self.assertRaisesRegex(ValueError, "BC53_THREADS_TOKEN"):
            collect_extra(dict(mode="threads_search", scope="postpartum_care",
                               query_language="en"), 14, 5, fetch, {})
