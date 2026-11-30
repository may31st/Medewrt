import json
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from extra_sources import collect_extra, localized


class ExtraSourcesTest(unittest.TestCase):
    def test_web_snapshot_detects_price_change_without_storing_text(self):
        from collect import web_rows
        source = dict(url="https://example.test", kind="baseline", snapshot_label="Example",
                      fingerprint_main=True)
        template = "<main><h1>Gói ở cữ</h1><p>{price}</p><script>random</script></main>"
        first = web_rows(source, template.format(price="1 triệu"))[0]
        second = web_rows(source, template.format(price="2 triệu"))[0]
        self.assertNotEqual(first["main_hash"], second["main_hash"])
        self.assertNotIn("triệu", repr(second))

    def test_naver_uses_korean_and_required_headers(self):
        source = dict(mode="naver_news", scope="confinement", query_language="ko")
        def fetch(url, headers=None):
            self.assertIn("산후조리원", parse_qs(urlsplit(url).query)["query"][0])
            self.assertEqual(headers["X-NCP-APIGW-API-KEY"], "fixture-key")
            return '{"items":[]}'
        self.assertEqual(collect_extra(source, 14, 5, fetch,
                         {"BC53_NAVER_ID": "fixture-id", "BC53_NAVER_KEY": "fixture-key"}), [])

    def test_global_queries_have_both_scopes_in_each_language(self):
        from extra_sources import TERMS
        self.assertGreaterEqual(len(TERMS), 27)  # every language of the Bing market list (19/11/2026)
        for language in TERMS:
            self.assertNotEqual(localized("confinement", language), localized("postpartum_care", language))

    def test_every_global_platform_covers_every_language(self):
        import json
        from pathlib import Path
        from extra_sources import TERMS
        registry = json.loads((Path(__file__).resolve().parents[1] / "sources.json").read_text(encoding="utf-8-sig"))
        langs = {e.get("query_language") for e in registry.values() if e.get("mode") == "youtube_search"}
        self.assertTrue(set(TERMS) <= langs, set(TERMS) - langs)
        # X (20/11/2026): grouped OR queries; every language's two terms must appear in one of them
        x_queries = " ".join(e["query"] for e in registry.values() if e.get("mode") == "x_recent")
        for lang, (conf, care) in TERMS.items():
            self.assertIn(f'"{conf}"', x_queries, lang)
            self.assertIn(f'"{care}"', x_queries, lang)
        self.assertTrue(all(len(e["query"]) <= 400 for e in registry.values() if e.get("mode") == "x_recent"))
        bluesky = {e.get("query_language") for e in registry.values() if e.get("mode") == "bluesky_search"}
        self.assertTrue(set(TERMS) <= bluesky, set(TERMS) - bluesky)
        self.assertTrue(all(e.get("raw_query") for e in registry.values() if e.get("mode") == "x_recent"))

    def test_missing_keys_stops_before_network(self):
        def fetch(*args, **kwargs):
            self.fail("attempted network without credentials")
        with self.assertRaisesRegex(ValueError, "BC53_X_BEARER_TOKEN"):
            collect_extra(dict(mode="x_recent", scope="confinement", query_language="vi"),
                          14, 5, fetch, {})

    def test_youtube_links_comments_to_video_and_keeps_text(self):
        now = datetime.now(timezone.utc).isoformat()
        def fetch(url, headers=None):
            self.assertEqual(headers["X-Goog-Api-Key"], "fixture")
            params = parse_qs(urlsplit(url).query)
            self.assertNotIn("key", params)
            if urlsplit(url).path.endswith("/search"):
                self.assertEqual(params["q"], ["ở cữ"])
                return json.dumps({"items": [{"id": {"videoId": "abcABC12345"},
                                              "snippet": {"publishedAt": now}}]})
            self.assertEqual(params["videoId"], ["abcABC12345"])
            return json.dumps({"items": [{"snippet": {"topLevelComment": {
                "id": "comment_1", "snippet": {"publishedAt": now, "textDisplay": "fixture text"},
            }}}]})
        rows = collect_extra(dict(mode="youtube_search", scope="confinement", query_language="vi"),
                             14, 5, fetch, {"BC53_YOUTUBE_KEY": "fixture"})
        self.assertEqual([row["kind"] for row in rows], ["post", "comment"])
        self.assertEqual(rows[1]["parent_native_id"], rows[0]["native_id"])
        # Text is stored since 18/11/2026; youtube_retention.py refreshes or deletes it within 30 days.
        self.assertEqual((rows[1]["evidence_excerpt"], rows[1]["text_scope"]), ("fixture text", "full"))
        self.assertNotIn("evidence_excerpt", rows[0])  # empty description stores nothing

    def test_bluesky_rejects_unrelated_text_and_keeps_post_text(self):
        from extra_sources import bluesky_rows
        cutoff = datetime(2026, 11, 1, tzinfo=timezone.utc)
        base = dict(uri="at://did:plc:abc/app.bsky.feed.post/xyz", labels=[])
        rows = bluesky_rows({"posts": [
            dict(base, record=dict(text="産後ケアの施設", createdAt="2026-11-10T00:00:00Z",
                                  reply={"parent": {"uri": "at://did:plc:abc/app.bsky.feed.post/parent"}})),
            dict(base, record=dict(text="旅行", createdAt="2026-11-10T00:00:00Z")),
        ]}, ("産後ケア",), cutoff)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "comment")
        self.assertTrue(rows[0]["parent_native_id"].endswith("/parent"))
        # Since 17/11/2026 the post text is kept as evidence; no author handle is stored.
        self.assertEqual(rows[0]["evidence_excerpt"], "産後ケアの施設")
        self.assertEqual(rows[0]["text_scope"], "full")


class XScweet(unittest.TestCase):
    """X routes through Scweet (19/11/2026): the cookie path, and the record shape from x_scweet.py."""

    def test_auth_token_uses_scweet_and_never_the_network_directly(self):
        import extra_sources
        from unittest import mock
        now = datetime.now(timezone.utc).isoformat()
        done = mock.Mock(returncode=0, stdout=json.dumps([dict(url="https://x.com/i/web/status/1", published_at=now),
                                                          dict(url="https://x.com/i/web/status/2", published_at="2020-01-01T00:00:00+00:00")]),
                         stderr="")
        def fetch(*args, **kwargs):
            self.fail("X API called although the Scweet cookie is set")
        with mock.patch.object(extra_sources, "SCWEET_PYTHON", mock.Mock(exists=lambda: True)), \
                mock.patch.object(extra_sources.subprocess, "run", return_value=done) as run:
            rows = collect_extra(dict(mode="x_recent", scope="confinement", query_language="ko"), 7, 5, fetch,
                                 {"BC53_X_AUTH_TOKEN": "fixture"})
        self.assertEqual([r["url"] for r in rows], ["https://x.com/i/web/status/1"])  # old post dropped by the window
        args = json.loads(run.call_args.args[0][-1])
        self.assertEqual((args["term"], args["lang"], args["limit"]), ("산후조리원", "ko", 5))
        self.assertEqual(run.call_args.kwargs["env"]["BC53_X_AUTH_TOKEN"], "fixture")

    def test_record_shape_skips_retweets_and_marks_replies(self):
        import x_scweet
        base = dict(tweet_id="2120884935460577437", timestamp="Thu Nov 12 14:22:27 +0000 2026", text=" 산후조리원 후기 ",
                    lang="ko", likes="3", comments="1", views="40", retweets="0", raw={})
        row = x_scweet.record(dict(base, in_reply_to_tweet_id="99"))
        self.assertEqual((row["kind"], row["parent_native_id"], row["evidence_excerpt"], row["like_count"]),
                         ("comment", "99", "산후조리원 후기", 3))
        self.assertEqual(row["url"], "https://x.com/i/web/status/2120884935460577437")
        self.assertTrue(row["published_at"].startswith("2026-11-12T14:22:27"))
        self.assertIsNone(x_scweet.record(dict(base, is_retweet=True)))
        self.assertIsNone(x_scweet.record(dict(base, raw={"legacy": {"possibly_sensitive": True}})))


class XExhausted(unittest.TestCase):
    def test_x_routes_stop_after_every_account_is_limited(self):
        import extra_sources
        from unittest import mock
        done = mock.Mock(returncode=3, stdout="", stderr="ACCOUNTS_EXHAUSTED")
        source = dict(mode="x_recent", scope="confinement", query_language="ko")
        with mock.patch.object(extra_sources, "SCWEET_PYTHON", mock.Mock(exists=lambda: True)), \
                mock.patch.object(extra_sources, "X_EXHAUSTED", False), \
                mock.patch.object(extra_sources.subprocess, "run", return_value=done) as run:
            with self.assertRaisesRegex(ValueError, "rate-limited"):
                collect_extra(source, 7, 5, None, {"BC53_X_AUTH_TOKEN": "a", "BC53_X_AUTH_TOKEN_2": "b"})
            self.assertEqual(run.call_args.kwargs["env"]["BC53_X_AUTH_TOKEN_2"], "b")
            with self.assertRaisesRegex(ValueError, "skipped"):
                collect_extra(source, 7, 5, None, {"BC53_X_AUTH_TOKEN": "a"})
            self.assertEqual(run.call_count, 1)


class BraveSearch(unittest.TestCase):
    """25/11/2026: news + web over the exact date window; page_age as the date; description + snippets as excerpt."""
    def test_dated_rows_from_news_and_web(self):
        from datetime import timedelta
        recent = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%S")
        calls = []

        def fetch(url, headers=None):
            calls.append((urlsplit(url).path, parse_qs(urlsplit(url).query), headers))
            if "/news/" in url:
                return json.dumps({"results": [{"url": "https://a.vn/x", "title": "<b>Ở cữ</b>", "page_age": recent,
                                                "description": "Mô tả", "extra_snippets": ["thêm"]}]})
            return json.dumps({"web": {"results": [{"url": "https://a.vn/x", "title": "trùng", "page_age": recent},
                                                   {"url": "https://b.vn/y", "title": "cũ", "page_age": "2020-01-01T00:00:00"},
                                                   {"url": "https://c.vn/z", "title": "không ngày"}]}})
        source = {"mode": "brave_web", "scope": "confinement", "query_language": "vi", "access": "credentials_required"}
        rows = collect_extra(source, 7, 25, fetch, {"BC53_BRAVE_KEY": "k"})
        self.assertEqual([(r["url"], r["kind"], r["title"], r["evidence_excerpt"]) for r in rows],
                         [("https://a.vn/x", "article", "Ở cữ", "Mô tả thêm")])
        self.assertEqual({c[0] for c in calls}, {"/res/v1/news/search", "/res/v1/web/search"})
        self.assertRegex(calls[0][1]["freshness"][0], r"^\d{4}-\d{2}-\d{2}to\d{4}-\d{2}-\d{2}$")
        self.assertEqual(calls[0][2]["X-Subscription-Token"], "k")

