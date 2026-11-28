import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from extra_sources import collect_extra


class TikTokTest(unittest.TestCase):
    video = "https://www.tiktok.com/@example/video/1234567890123456789"

    def test_apify_search_is_bounded_and_saves_only_video_metadata(self):
        recent = datetime.now(timezone.utc).isoformat()
        videos = json.dumps([
            {"id": "1234567890123456789", "webVideoUrl": self.video + "?tracking=1",
             "createTimeISO": recent, "text": "Postpartum care products", "commentCount": 12},
            {"id": "1234567890123456789", "webVideoUrl": "https://example.org/video/1234567890123456789",
             "createTimeISO": recent},
        ])
        limits = json.dumps({"data": {"current": {"monthlyUsageUsd": 0.5}, "limits": {"maxMonthlyUsageUsd": 5}}})
        started = json.dumps({"data": {"id": "run1", "status": "SUCCEEDED", "defaultDatasetId": "set1"}})
        fetch = Mock(side_effect=lambda url, **kwargs: limits if url.endswith("/users/me/limits")
                     else started if "/runs?" in url else videos)
        rows = collect_extra({"mode": "apify_tiktok", "scope": "postpartum_care",
                              "query_languages": ["vi", "en"]},
                             7, 5, fetch, {"BC53_APIFY_TOKEN": "test-token"})
        self.assertEqual([row["url"] for row in rows], [self.video])
        self.assertNotIn("text", rows[0])
        self.assertEqual(rows[0]["evidence_excerpt"], "Postpartum care products")
        self.assertEqual(rows[0]["comment_count"], 12)
        args, kwargs = next(call for call in fetch.call_args_list if "/runs?" in call.args[0])
        self.assertTrue(any("/datasets/set1/items" in call.args[0] for call in fetch.call_args_list))
        self.assertEqual(parse_qs(urlsplit(args[0]).query)["maxTotalChargeUsd"], ["0.15"])
        self.assertNotIn("test-token", args[0])
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-token")
        self.assertEqual(len(json.loads(kwargs["data"])["searchQueries"]), 2)
        self.assertEqual(json.loads(kwargs["data"])["videoSearchDateFilter"], "PAST_WEEK")

    @patch("tiktok_sources.omkar_page")
    def test_new_comment_on_old_video_is_retained(self, page):
        now = datetime.now(timezone.utc)
        page.return_value = [
            {"id": "111", "video_id": "1234567890123456789", "created_at": now.isoformat(),
             "like_count": 42, "text": "private detail", "user": {"name": "test"}},
            {"id": "222", "video_id": "1234567890123456789",
             "created_at": (now - timedelta(days=10)).isoformat()},
        ]
        rows = collect_extra({"mode": "omkar_tiktok_comments", "video_url": self.video},
                             7, 10, Mock())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], self.video + "?comment_id=111")
        self.assertEqual(rows[0]["parent_native_id"], "1234567890123456789")
        self.assertEqual(rows[0]["like_count"], 42)
        self.assertNotIn("text", rows[0])
        self.assertNotIn("user", rows[0])


class ApifyRuns(unittest.TestCase):
    """apify_sources (19/11/2026): budget stop, start-poll-read runs, Facebook and Xiaohongshu rows."""

    def fake(self, items, used=0.5, status="SUCCEEDED"):
        limits = json.dumps({"data": {"current": {"monthlyUsageUsd": used}, "limits": {"maxMonthlyUsageUsd": 5}}})
        runs = iter([{"id": "r1", "status": "RUNNING", "defaultDatasetId": "d1"},
                     {"id": "r1", "status": status, "defaultDatasetId": "d1"}])

        def fetch(url, **kwargs):
            if url.endswith("/users/me/limits"):
                return limits
            if "/runs?" in url or "/actor-runs/" in url:
                return json.dumps({"data": next(runs)})
            return json.dumps(items)
        return Mock(side_effect=fetch)

    def test_budget_ceiling_stops_before_any_run(self):
        import apify_sources
        fetch = self.fake([], used=4.6)
        with self.assertRaisesRegex(ValueError, "budget"):
            apify_sources.apify_xhs({"per_term": 5}, ["月子中心"], "t", datetime.now(timezone.utc), 10, fetch,
                                    lambda value, cutoff: value, env={})
        self.assertEqual(fetch.call_count, 1)

    def test_timed_out_run_keeps_its_partial_items_and_rows_are_clean(self):
        import apify_sources
        from extra_sources import timestamp
        now = datetime.now(timezone.utc)
        items = [{"url": "https://www.facebook.com/a/posts/1?__cft__=x", "text": "Trung tâm chăm sóc sau sinh",
                  "time": now.isoformat(), "likes": "3", "shares": 0, "postId": "1", "paidPartnership": True,
                  "user": {"name": "private"}},
                 {"url": "https://example.org/x", "text": "not facebook", "time": now.isoformat()}]
        with patch.object(apify_sources.time, "sleep"):
            rows = apify_sources.apify_facebook({"per_term": 2}, ["a", "a", "b"], "t", now - timedelta(days=7), 10,
                                                self.fake(items, status="TIMED-OUT"), timestamp, env={})
        self.assertEqual([r["url"] for r in rows], ["https://www.facebook.com/a/posts/1"])
        self.assertEqual((rows[0]["like_count"], rows[0]["sponsored"]), (3, True))
        self.assertNotIn("user", rows[0])

    def test_xhs_note_rows(self):
        import apify_sources
        from extra_sources import timestamp
        now = datetime.now(timezone.utc)
        items = [{"note_id": "6afefc090000000014010800", "title": "时悦月子 第17天饭菜", "summary": "月子餐",
                  "publish_time": int(now.timestamp()), "like_count": 2, "is_cooperation_note": True,
                  "author_name": "private"}]
        with patch.object(apify_sources.time, "sleep"):
            rows = apify_sources.apify_xhs({"per_term": 5}, ["月子中心"], "t", now - timedelta(days=7), 10,
                                           self.fake(items), timestamp, env={})
        self.assertEqual(rows[0]["url"], "https://www.xiaohongshu.com/explore/6afefc090000000014010800")
        self.assertEqual((rows[0]["evidence_excerpt"], rows[0]["sponsored"]), ("时悦月子 第17天饭菜\n月子餐", True))
        self.assertNotIn("author_name", rows[0])


class ApifyTokenPerRoute(unittest.TestCase):
    def test_route_can_use_a_second_account(self):
        import collect
        from unittest.mock import patch as p
        route = {"mode": "apify_facebook", "access": "credentials_required", "token_env": "BC53_APIFY_TOKEN_2"}
        with p.dict("os.environ", {"BC53_APIFY_TOKEN": "a", "BC53_APIFY_TOKEN_2": ""}):
            self.assertFalse(collect.source_enabled(route))
        with p.dict("os.environ", {"BC53_APIFY_TOKEN": "", "BC53_APIFY_TOKEN_2": "b"}):
            self.assertTrue(collect.source_enabled(route))


class InstagramThreads(unittest.TestCase):
    def test_instagram_rows_keep_caption_and_drop_author(self):
        import apify_sources
        from extra_sources import timestamp
        now = datetime.now(timezone.utc)
        items = [{"shortCode": "DXtbKfmkvB0", "caption": "산후조리원 후기", "timestamp": now.isoformat(), "likesCount": -1,
                  "commentsCount": 4, "paidPartnership": False, "ownerUsername": "private", "id": "1"},
                 {"shortCode": "old", "caption": "x", "timestamp": "2020-01-01T00:00:00Z"}]
        rows = apify_sources.instagram_rows(items, now - timedelta(days=9), timestamp)
        self.assertEqual([r["url"] for r in rows], ["https://www.instagram.com/p/DXtbKfmkvB0/"])
        self.assertIsNone(rows[0]["like_count"])  # -1 means hidden
        self.assertNotIn("ownerUsername", rows[0])

    def test_threads_rows_mark_replies_and_skip_reposts(self):
        import apify_sources
        from extra_sources import timestamp
        now = datetime.now(timezone.utc)
        base = {"url": "https://www.threads.com/t/DfzVtCzH1v6", "text": "산후조리원 대기 20번", "timestamp": int(now.timestamp()),
                "likeCount": 23, "replyCount": 20, "username": "private"}
        rows = apify_sources.threads_rows([dict(base, isReply=True), dict(base, url="https://www.threads.com/t/X", isRepost=True)],
                                          now - timedelta(days=9), timestamp)
        self.assertEqual([(r["kind"], r["comment_count"]) for r in rows], [("comment", 20)])
        self.assertNotIn("username", rows[0])

    def test_hashtags_cover_every_language_and_apify_platforms_run_in_parallel(self):
        import collect
        from extra_sources import HASHTAGS, TERMS
        self.assertEqual(set(HASHTAGS), set(TERMS))
        self.assertTrue(all(" " not in tag for pair in HASHTAGS.values() for tag in pair))
        keys = {collect.host_key({"mode": m, "token_env": t}) for m, t in
                (("apify_tiktok", "BC53_APIFY_TOKEN"), ("apify_facebook", "BC53_APIFY_TOKEN"), ("apify_threads", "BC53_APIFY_TOKEN_2"))}
        self.assertEqual(len(keys), 3)


class NaverApify(unittest.TestCase):
    def test_naver_dates_and_blog_cafe_rows(self):
        import apify_sources
        from extra_sources import timestamp
        self.assertEqual(apify_sources.naver_date("2026. 11. 20. 0:27"), "2026-11-20T00:27:00+09:00")
        now = datetime.now(timezone.utc)
        items = [{"type": "blog", "url": "https://blog.naver.com/a/224484089042?x=1", "title": "산후조리원 9박 10일 후기",
                  "content": "본문", "date": now.astimezone(apify_sources.KST).strftime("%Y. %m. %d. %H:%M"),
                  "sponsored": False, "affiliate": True, "selfPaidClaim": True, "author": "private"},
                 {"type": "cafe", "url": "https://example.org/x", "title": "x", "date": now.isoformat()}]
        rows = apify_sources.naver_rows(items, now - timedelta(days=9), timestamp)
        self.assertEqual([r["url"] for r in rows], ["https://blog.naver.com/a/224484089042"])
        self.assertEqual((rows[0]["sponsored"], rows[0]["self_paid"], rows[0]["language"]), (True, True, "ko"))
        self.assertNotIn("author", rows[0])

    def test_place_reviews_become_one_record_per_review(self):
        import apify_sources
        from extra_sources import timestamp
        now = datetime.now(timezone.utc)
        items = [{"placeId": "1023538344", "placeName": "ANIDAR 산후조리원", "placeCategory": "산후조리원",
                  "reviewId": "r1", "reviewText": "만족스러워요", "reviewDate": now.date().isoformat(), "reviewRating": 5,
                  "reviewerName": "private"},
                 {"placeId": "1023538344", "reviewId": "r2", "reviewText": "old", "reviewDate": "2020-01-01"}]
        rows = apify_sources.naver_place_rows(items, now - timedelta(days=9), timestamp)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["kind"], rows[0]["parent_native_id"], rows[0]["rating"]), ("comment", "1023538344", 5))
        self.assertIn("ANIDAR", rows[0]["title"])
        self.assertNotIn("reviewerName", rows[0])
