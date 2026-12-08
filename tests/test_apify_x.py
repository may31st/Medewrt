import json
import unittest
from datetime import datetime, timezone

import apify_sources
from extra_sources import timestamp

CUTOFF = datetime(2026, 12, 1, tzinfo=timezone.utc)


def tweet(**kw):
    base = dict(type="tweet", id="1865000000000000001", text="Ở cữ ở trung tâm có đáng không?",
                createdAt="Tue Dec 08 01:00:00 +0000 2026", lang="vi", isReply=False, isRetweet=False,
                likeCount=3, replyCount=1, retweetCount=0)
    return dict(base, **kw)


class ApifyX(unittest.TestCase):
    def test_x_date_reads_x_api_format(self):
        self.assertEqual(apify_sources.x_date("Tue Dec 08 01:00:00 +0000 2026"), "2026-12-08T01:00:00+00:00")
        self.assertEqual(apify_sources.x_date("2026-12-08T01:00:00Z"), "2026-12-08T01:00:00Z")
        self.assertIsNone(apify_sources.x_date(None))

    def test_rows_keep_posts_and_replies_drop_retweets_and_old(self):
        items = [tweet(), tweet(id="2", isRetweet=True), tweet(id="3", createdAt="Mon Nov 02 01:00:00 +0000 2026"),
                 tweet(id="4", isReply=True, inReplyToId="1"), tweet(id="x5"), tweet(id="6", text=" "),
                 tweet(id="7", type="user"), tweet(id="8", lang="und")]
        rows = {r["native_id"]: r for r in apify_sources.x_rows(items, CUTOFF, timestamp)}
        self.assertEqual(set(rows), {"1865000000000000001", "4", "8"})
        first = rows["1865000000000000001"]
        self.assertEqual(first["url"], "https://x.com/i/web/status/1865000000000000001")
        self.assertEqual((first["kind"], first["language"], first["like_count"]), ("post", "vi", 3))
        self.assertEqual((rows["4"]["kind"], rows["4"]["parent_native_id"]), ("comment", "1"))
        self.assertIsNone(rows["8"]["language"])
        self.assertNotIn("author", json.dumps(rows))

    def test_payload_adds_window_and_drops_retweets(self):
        sent = {}

        def run_actor(actor, payload, token, fetch, cap, **kw):
            sent.update(actor=actor, payload=payload, cap=cap, fields=kw.get("fields"))
            return [tweet()]

        old_run, old_budget = apify_sources.run_actor, apify_sources.check_budget
        apify_sources.run_actor, apify_sources.check_budget = run_actor, lambda *a, **k: (0, 4.5)
        try:
            rows = apify_sources.apify_x({"per_term": 5, "date_to": "2026-12-07", "min_faves": 10}, ["a OR b", "a OR b", "c"], "t",
                                         CUTOFF, 10, None, timestamp)
        finally:
            apify_sources.run_actor, apify_sources.check_budget = old_run, old_budget
        self.assertEqual(len(rows), 1)
        self.assertEqual(sent["actor"], apify_sources.X_SEARCH)
        self.assertEqual(sent["payload"]["searchTerms"],
                         ["(a OR b) -filter:retweets min_faves:10 since:2026-12-01 until:2026-12-07",
                          "(c) -filter:retweets min_faves:10 since:2026-12-01 until:2026-12-07"])
        self.assertEqual(sent["payload"]["maxItems"], 20)  # the actor's floor
        self.assertIn("createdAt", sent["fields"])

    def test_routes_registered(self):
        import collect
        from extra_sources import MODES
        src = json.load(open(collect.ROOT / "sources.json", encoding="utf-8")) if hasattr(collect, "ROOT") else None
        self.assertIn("apify_x", MODES)
        self.assertEqual(collect.PLATFORM_BY_MODE["apify_x"], "x.com")
        if src:
            route = src["S11-x-apify-conf"]
            self.assertEqual((route["mode"], route["token_env"], len(route["queries"])), ("apify_x", "BC53_APIFY_TOKEN_3", 2))


if __name__ == "__main__":
    unittest.main()
