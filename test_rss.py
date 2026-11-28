import unittest
from collect import rss_rows

class RssTest(unittest.TestCase):
    def test_rss_filters_and_normalizes_date(self):
        xml = '''<rss><channel>
        <item><title>Chăm sóc sau sinh</title><link>https://example.org/a#ref</link>
        <guid>a-1</guid><pubDate>Thu, 12 Nov 2026 10:00:00 +0700</pubDate></item>
        <item><title>Other news</title><link>https://example.org/b</link></item>
        </channel></rss>'''
        rows = rss_rows({"url": "https://example.org/rss", "keywords": ["sau sinh"]}, xml)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["published_at"], "2026-11-12T03:00:00+00:00")
        self.assertEqual(rows[0]["url"], "https://example.org/a")
        self.assertEqual(rows[0]["native_id"], "a-1")

    def test_atom_missing_date_and_bad_url(self):
        xml = '''<feed xmlns="http://www.w3.org/2005/Atom">
        <entry><title>Postpartum care</title><link href="/good"/><id>a</id></entry>
        <entry><title>Spam</title><link href="javascript:bad"/></entry></feed>'''
        rows = rss_rows({"url": "https://example.org/rss"}, xml)
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["published_at"])
        self.assertEqual(rows[0]["url"], "https://example.org/good")
