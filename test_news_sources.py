import unittest
from datetime import datetime, timezone
from urllib.error import HTTPError

from article_text import Robots, enrich
from news_sources import bing_rows, gdelt_rows, openalex_rows

CUTOFF = datetime(2026, 11, 1, tzinfo=timezone.utc)
BING = """<?xml version="1.0"?><rss xmlns:News="https://www.bing.com/news"><channel>
<item><title>산후조리원 아기 SOS</title>
<link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;url=https%3a%2f%2fnews.example.kr%2fa%3futm_source%3dx%26id%3d7&amp;c=1</link>
<description>지난 1일 &lt;b&gt;산후조리원&lt;/b&gt;</description><pubDate>Mon, 16 Nov 2026 17:44:03 GMT</pubDate>
<News:Source>SBS</News:Source></item>
<item><title>Old</title><link>https://old.example.kr/a</link><pubDate>Mon, 05 Oct 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""


class NewsSourceTests(unittest.TestCase):
    def test_bing_unwraps_target_and_drops_tracking_and_old_items(self):
        rows = bing_rows(BING, dict(market="KR", query_language="ko"), CUTOFF)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], "https://news.example.kr/a?id=7")
        self.assertEqual(rows[0]["publisher"], "SBS")
        self.assertEqual(rows[0]["search_market"], "KR")
        self.assertEqual(rows[0]["evidence_excerpt"], "지난 1일 산후조리원")
        self.assertEqual(rows[0]["text_scope"], "search_snippet")

    def test_gdelt_seen_date_is_not_a_publication_date(self):
        rows = gdelt_rows({"articles": [{"url": "https://a.example.sg/x", "title": "Confinement",
                                         "seendate": "20261110T050000Z", "sourcecountry": "Singapore",
                                         "domain": "a.example.sg", "language": "English"}]}, {})
        self.assertIsNone(rows[0]["published_at"])
        self.assertEqual(rows[0]["gdelt_seen_at"], "2026-11-10T05:00:00+00:00")
        self.assertEqual(rows[0]["publisher_country"], "SG")

    def test_openalex_rebuilds_abstract_and_author_country(self):
        rows = openalex_rows({"results": [{
            "id": "https://openalex.org/W1", "doi": "https://doi.org/10.1/ABC", "title": "Omugwo practice",
            "publication_date": "2026-10-08", "abstract_inverted_index": {"care": [1], "Postnatal": [0]},
            "authorships": [{"countries": ["NG"]}], "open_access": {"is_oa": True}, "primary_location": {}}]})
        self.assertEqual(rows[0]["evidence_excerpt"], "Postnatal care")
        self.assertEqual(rows[0]["affiliation_country"], "NG")
        self.assertEqual(rows[0]["url"], "https://doi.org/10.1/abc")


class ArticleTextTests(unittest.TestCase):
    def test_enrich_respects_robots_and_known_text(self):
        body = "<html><body><article><h1>T</h1>" + "<p>Trung tâm ở cữ mở gói 28 đêm tại Hà Nội.</p>" * 20 + "</article></body></html>"
        pages = {"https://a.vn/robots.txt": "User-agent: *\nDisallow: /private/", "https://a.vn/news": body}

        def fetch(url):
            if url not in pages:
                raise HTTPError(url, 404, "nf", None, None)
            return pages[url]

        rows = [dict(url="https://a.vn/news"), dict(url="https://a.vn/private/x"), dict(url="https://a.vn/seen")]
        rows, stats = enrich(rows, fetch, known={"https://a.vn/seen"}, limit=5, robots=Robots(fetch), delay=0)
        self.assertEqual(rows[0]["text_scope"], "article")
        self.assertIn("gói 28 đêm", rows[0]["evidence_excerpt"])
        self.assertEqual(rows[1]["text_status"], "robots_disallow")
        self.assertNotIn("text_status", rows[2])
        self.assertEqual(stats["extracted"], 1)

    def test_unreachable_robots_blocks_fetch(self):
        def fetch(url):
            raise OSError("down")
        self.assertFalse(Robots(fetch).allows("https://b.vn/x"))


if __name__ == "__main__":
    unittest.main()


class TikHubTests(unittest.TestCase):
    def test_videos_need_term_and_recent_date_and_comments_drop_authors(self):
        from tikhub_sources import comment_rows, video_rows
        data = {"search_item_list": [
            {"aweme_info": {"aweme_id": "7706177596010122497", "create_time": 1794000000, "desc": "Review trung tâm ở cữ",
                            "region": "VN", "statistics": {"comment_count": 3}}},
            {"aweme_info": {"aweme_id": "7706177596010122498", "create_time": 1794000000, "desc": "du lịch"}},
            {"aweme_info": {"aweme_id": "7706177596010122499", "create_time": 1600000000, "desc": "ở cữ"}}]}
        rows = video_rows(data, ["ở cữ"], CUTOFF, "VN")
        self.assertEqual([row["native_id"] for row in rows], ["7706177596010122497"])
        self.assertEqual(rows[0]["evidence_excerpt"], "Review trung tâm ở cữ")
        comments = comment_rows({"comments": [{"cid": "1", "create_time": 1794000000, "text": "Giá bao nhiêu?",
                                               "user": {"nickname": "secret"}}]}, rows[0]["native_id"], CUTOFF)
        self.assertEqual(comments[0]["parent_native_id"], "7706177596010122497")
        self.assertNotIn("secret", repr(comments))


class FreeSocialTests(unittest.TestCase):
    def test_bilibili_strips_markup_and_old_videos(self):
        from social_free import bilibili_rows
        rows = bilibili_rows([{"bvid": "BV1bpW968EcX", "pubdate": "1794885600", "title": '<em class="keyword">坐月子</em>：仪式',
                               "description": "生完孩子", "play": "42", "review": "0"},
                              {"bvid": "BV1bpW968EcY", "pubdate": "1500000000", "title": "old"}], CUTOFF)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "坐月子 ：仪式")
        self.assertEqual(rows[0]["view_count"], 42)

    def test_arctic_keeps_post_text_without_author(self):
        from social_free import arctic_rows
        rows = arctic_rows({"data": [{"id": "1abcde", "created_utc": 1794801334, "title": "Confinement nanny cost?",
                                      "selftext": "Quoted 3800 SGD", "author": "someone", "subreddit": "singapore"}]}, CUTOFF)
        self.assertEqual(rows[0]["url"], "https://www.reddit.com/comments/1abcde")
        self.assertIn("3800 SGD", rows[0]["evidence_excerpt"])
        self.assertNotIn("someone", repr(rows))


class NewsletterTests(unittest.TestCase):
    def test_keeps_publisher_links_and_drops_unsubscribe(self):
        from newsletter_imap import message_rows
        raw = ("Message-ID: <a1@stat>\r\nDate: Mon, 16 Nov 2026 10:00:00 +0000\r\nSubject: Morning Rounds\r\n"
               "Content-Type: text/html; charset=utf-8\r\n\r\n"
               '<a href="https://click.example.com/r?url=https%3A%2F%2Fwww.statnews.com%2F2026%2F11%2F16%2Fpostpartum-care-medicaid%2F%3Futm_source%3Dx">'
               "Medicaid expands postpartum care coverage in more states</a>"
               '<a href="https://www.statnews.com/unsubscribe?id=1">Unsubscribe from this newsletter please</a>'
               '<a href="https://evil.example.org/a">Click here for a free prize and more text</a>').encode()
        rows = message_rows(raw, dict(link_hosts=["statnews.com"], publisher="STAT"))
        self.assertEqual([r["url"] for r in rows], ["https://www.statnews.com/2026/11/16/postpartum-care-medicaid"])
        self.assertEqual(rows[0]["date_basis"], "newsletter_received")
        self.assertEqual(rows[0]["native_id"], "<a1@stat>")
