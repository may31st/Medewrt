"""Phase 0: record contract, generic link titles, relevance hint, route health."""
import json
import unittest
from datetime import datetime, timedelta, timezone

from article_text import enrich
from collect import connect, save, web_rows
from record_contract import conform, conform_all, generic_title
from relevance import assess
from route_health import catch_up_days, compute, route_state, should_rest


class ContractTest(unittest.TestCase):
    def test_defaults_follow_mode_and_are_idempotent(self):
        row, issues = conform(dict(url="https://x.org/a", title="Postpartum care", kind="article",
                                   published_at="2026-11-10", evidence_excerpt="text"), "rss")
        self.assertEqual((row["date_basis"], row["text_scope"], issues), ("feed_item", "feed_summary", []))
        self.assertEqual(conform(row, "rss")[0], row)
        social, _ = conform(dict(url="https://t.co/v", title="TikTok public video", kind="post",
                                 published_at="2026-11-10T01:00:00+00:00", evidence_excerpt="ở cữ"), "tikhub_tiktok")
        self.assertEqual((social["date_basis"], social["text_scope"]), ("platform_timestamp", "full"))

    def test_existing_values_are_kept_and_missing_date_is_unknown(self):
        row, _ = conform(dict(url="https://x.org/a", title="T", kind="article", published_at="2026-11-10",
                              date_basis="page_metadata", text_scope="article", evidence_excerpt="x"), "web")
        self.assertEqual((row["date_basis"], row["text_scope"]), ("page_metadata", "article"))
        row, _ = conform(dict(url="https://x.org/b", title="T", kind="research", published_at=None), "crossref")
        self.assertEqual((row["date_basis"], row["text_scope"]), ("unknown", "none"))

    def test_bad_rows_are_dropped_or_flagged(self):
        kept, issues = conform_all([dict(url="javascript:x", title="A"),
                                    dict(url="https://x.org/c", title="Read more", kind="announcement"),
                                    dict(url="https://x.org/d", title="T", kind="weird", published_at="Mon 3rd")], "web")
        self.assertEqual(len(kept), 2)
        self.assertEqual(kept[0]["title_status"], "generic_link_text")
        self.assertEqual(issues, {"invalid_url": 1, "generic_title": 1, "unknown_kind": 1, "unparsed_date": 1})

    def test_generic_titles_in_several_languages(self):
        for text in ("Read more", "  READ MORE »", "Lire la suite", "Xem thêm", "더보기", "Weiterlesen", "Learn more about us"):
            self.assertTrue(generic_title(text), text)
        for text in ("Medela launches a new breast pump", "More mothers use postpartum care", "Reading the data"):
            self.assertFalse(generic_title(text), text)


class GenericTitleCollectionTest(unittest.TestCase):
    def test_listing_keeps_headline_over_button_text(self):
        html = ('<a href="/news/a">Read more</a><a href="/news/a">Medela opens a lactation lab</a>'
                '<a href="/news/b">Postpartum study results</a><a href="/news/b">Read more</a>')
        rows = web_rows(dict(url="https://x.org/news", kind="announcement", prefix="/news/"), html)
        self.assertEqual(sorted(r["title"] for r in rows), ["Medela opens a lactation lab", "Postpartum study results"])

    def test_enrich_replaces_button_title_and_refetches_known_text(self):
        class Allow:
            def allows(self, url):
                return True
        body = "<html><head><title>Medela supports new mothers</title></head><body><article><h1>Medela supports new mothers</h1><p>" \
               + "Postpartum support for mothers. " * 20 + "</p></article></body></html>"
        rows = [dict(url="https://x.org/news/a", title="Read more", text_scope="article", evidence_excerpt="old")]
        rows, stats = enrich(rows, lambda url: body, known={"https://x.org/news/a"}, limit=5, robots=Allow(), delay=0)
        self.assertEqual(stats["extracted"], 1)
        self.assertEqual((rows[0]["title"], rows[0]["link_text"], rows[0]["title_basis"]),
                         ("Medela supports new mothers", "Read more", "page_metadata"))


class RelevanceTest(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(assess(dict(title="TikTok public video", evidence_excerpt="kinh nghiệm ở cữ"))["relevance_hint"], "high")
        self.assertEqual(assess(dict(title="産後ケア施設の料金"))["relevance_hint"], "high")
        self.assertEqual(assess(dict(title="Wochenbett zu Hause"))["relevance_hint"], "high")
        self.assertEqual(assess(dict(title="Breastfeeding support grows"))["relevance_hint"], "medium")
        self.assertEqual(assess(dict(title="Pemberian ASI eksklusif"))["relevance_hint"], "medium")
        self.assertEqual(assess(dict(title="Confinement of plasma in a tokamak"))["relevance_hint"], "low")
        self.assertEqual(assess(dict(title="Covid cuarentena en Madrid"))["relevance_hint"], "low")

    def test_only_the_start_of_long_text_counts(self):
        text = "Hospital budget news. " * 200 + "postpartum"
        self.assertEqual(assess(dict(title="Budget", evidence_excerpt=text))["relevance_hint"], "low")


class RouteHealthTest(unittest.TestCase):
    def test_states(self):
        day = lambda n: (datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(days=n)).isoformat()
        self.assertEqual(route_state([], False)[0], "disabled")
        self.assertEqual(route_state([], True)[0], "never_run")
        self.assertEqual(route_state([(day(0), "ok", 3)], True)[0], "healthy")
        zeros = [(day(n * 3), "ok", 0) for n in range(4)]
        self.assertEqual(route_state(zeros, True)[0], "dormant")          # 4 empty attempts over 9 days
        self.assertEqual(route_state([(day(n * 2), "ok", 0) for n in range(4)], True)[0], "quiet")  # only 6 days
        self.assertEqual(route_state(zeros[:3], True)[0], "quiet")
        same_day = [(day(0), "ok", 0)] * 6
        self.assertEqual(route_state(same_day, True)[0], "quiet")          # many test runs in one day are not dormancy
        self.assertEqual(route_state([(day(n), "error", 0) for n in range(3)], True)[0], "failing")
        self.assertEqual(route_state([(day(0), "error", 0), (day(1), "ok", 2)], True)[0], "healthy")
        self.assertEqual(route_state([(day(0), "ok", 2), (day(1), "error", 0)], True)[0], "erroring")

    def test_rest_until_weekly_probe(self):
        now = datetime(2026, 11, 20, tzinfo=timezone.utc)
        self.assertTrue(should_rest(dict(state="dormant", last_attempt_at="2026-11-18T00:00:00+00:00"), now))
        # one weekly run later the route still rests; it is probed on the run after (14 days)
        self.assertTrue(should_rest(dict(state="dormant", last_attempt_at="2026-11-13T00:00:00+00:00"), now))
        self.assertFalse(should_rest(dict(state="dormant", last_attempt_at="2026-11-05T00:00:00+00:00"), now))
        self.assertFalse(should_rest(dict(state="quiet", last_attempt_at="2026-11-19T00:00:00+00:00"), now))

    def test_catch_up_window(self):
        now = datetime(2026, 11, 20, 6, 30, tzinfo=timezone.utc)
        self.assertEqual(catch_up_days({}, 3, now), 3)
        self.assertEqual(catch_up_days(dict(last_ok_at="2026-11-19T06:30:00+00:00"), 3, now), 3)
        self.assertEqual(catch_up_days(dict(last_ok_at="2026-11-10T06:30:00+00:00"), 3, now), 12)  # weekly probe
        self.assertEqual(catch_up_days(dict(last_ok_at="2026-01-01T00:00:00+00:00"), 3, now), 90)

    def test_compute_counts_unique_and_relevant_items(self):
        db = connect(":memory:")
        save(db, "A", "s", [dict(url="https://x.org/1", title="Postpartum care", kind="article", published_at=None),
                            dict(url="https://x.org/2", title="Football", kind="article", published_at=None)])
        save(db, "B", "s", [dict(url="https://x.org/1", title="Postpartum care", kind="article", published_at=None)])
        db.execute("INSERT INTO runs(source_id,observed_at,status,found,added,changed,detail,duration_ms) "
                   "VALUES ('A','2026-11-17T00:00:00+00:00','ok',2,2,0,'',1200)")
        routes = compute(db, {"A": {"mode": "rss"}, "B": {"mode": "rss"}}, enabled={"A", "B"})
        self.assertEqual((routes["A"]["items"], routes["A"]["unique_items"], routes["A"]["high_items"]), (2, 1, 1))
        self.assertEqual((routes["A"]["state"], routes["B"]["state"]), ("healthy", "never_run"))
        self.assertEqual(routes["A"]["median_duration_s"], 1.2)


if __name__ == "__main__":
    unittest.main()
