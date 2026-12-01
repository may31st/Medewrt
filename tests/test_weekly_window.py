import json
import unittest
from datetime import date, datetime

from weekly_window import VN, bounds, content_changed_at, previous_week, window_basis


class WeeklyWindowTest(unittest.TestCase):
    def setUp(self):
        self.start, self.end = bounds(date(2026, 11, 9), date(2026, 11, 15))
        self.snapshot = datetime(2026, 11, 16, 9, 40, tzinfo=VN)

    def basis(self, record, previous_cutoff=None):
        return window_basis(record, self.start, self.end, self.snapshot, previous_cutoff)

    def test_previous_week_from_any_day(self):
        self.assertEqual(previous_week(date(2026, 11, 16)), (date(2026, 11, 9), date(2026, 11, 15)))   # Monday
        self.assertEqual(previous_week(date(2026, 11, 22)), (date(2026, 11, 9), date(2026, 11, 15)))   # Sunday
        self.assertEqual(previous_week(date(2026, 1, 5)), (date(2025, 12, 29), date(2026, 1, 4)))       # across a year

    def test_published_edges_in_vietnam_time(self):
        self.assertEqual(self.basis(dict(published_at="2026-11-09T00:00:00+07:00")), "published")
        self.assertEqual(self.basis(dict(published_at="2026-11-08T16:59:59+00:00")), None)     # Sun 23:59:59 VN
        self.assertEqual(self.basis(dict(published_at="2026-11-15T16:59:59+00:00")), "published")  # Sun 23:59:59 VN
        self.assertEqual(self.basis(dict(published_at="2026-11-15T17:00:00+00:00")), None)     # Mon 00:00 VN
        self.assertEqual(self.basis(dict(published_at="2026-11-15")), "published")             # date-only = VN date

    def test_undated_uses_first_seen_up_to_the_snapshot(self):
        self.assertEqual(self.basis(dict(published_at=None, first_seen_at="2026-11-16T01:00:00+00:00")), "first_seen")
        self.assertEqual(self.basis(dict(published_at=None, first_seen_at="2026-11-08T10:00:00+00:00")), None)

    def test_late_arrivals_are_carried_once(self):
        late = dict(published_at="2026-11-05", first_seen_at="2026-11-12T02:00:00+00:00")
        self.assertEqual(self.basis(late, previous_cutoff=datetime(2026, 11, 9, 9, 40, tzinfo=VN)), "late_arrival")
        seen_last_week = dict(published_at="2026-11-05", first_seen_at="2026-11-06T02:00:00+00:00")
        self.assertIsNone(self.basis(seen_last_week, previous_cutoff=datetime(2026, 11, 9, 9, 40, tzinfo=VN)))
        cutoff = datetime(2026, 11, 9, 9, 40, tzinfo=VN)
        self.assertIsNone(self.basis(dict(published_at="2026-09-01", first_seen_at="2026-11-12T02:00:00+00:00"), cutoff))
        self.assertIsNone(self.basis(late))  # first weekly snapshot: no earlier report, so backfill is not "late"

    def test_baseline_pages_count_when_their_text_changes(self):
        self.assertEqual(self.basis(dict(kind="baseline", content_changed_at="2026-11-10T03:00:00+00:00")), "page_change")
        self.assertIsNone(self.basis(dict(kind="baseline", content_changed_at="2026-11-01T03:00:00+00:00")))
        self.assertIsNone(self.basis(dict(kind="baseline", content_changed_at=None, observed_at="2026-11-10T03:00:00+00:00")))
        page = lambda text, extra=None: json.dumps(dict(evidence_excerpt=text, **(extra or {})))
        self.assertIsNone(content_changed_at([(page("a"), "t1"), (page("a", dict(date_basis="unknown")), "t2")]))
        self.assertEqual(content_changed_at([(page("a"), "t1"), (page("b"), "t2"), (page("b", dict(x=1)), "t3")]), "t2")
        no_text = json.dumps(dict(heading_hash="h"))
        self.assertIsNone(content_changed_at([(no_text, "t1"), (json.dumps(dict(heading_hash="h", evidence_excerpt="a")), "t2")]))

    def test_page_that_comes_back_or_changes_headings_only_did_not_change(self):
        # 01/12/2026: heracare.vn showed a host error page for a while, then its old text; cdc.gov changed headings only
        page = lambda text, heading="h": json.dumps(dict(heading_hash=heading, main_hash=text, evidence_excerpt=text))
        self.assertIsNone(content_changed_at([(page("a"), "t1"), (page("LiteSpeed"), "t2"), (page("a"), "t3")]))
        self.assertIsNone(content_changed_at([(page("a"), "t1"), (page("a", "h2"), "t2")]))
        self.assertEqual(content_changed_at([(page("a"), "t1"), (page("err"), "t2"), (page("b"), "t3")]), "t3")

    def test_publication_after_first_sight_is_an_update_date(self):
        # welt.de comparison page first seen 17/11 and re-dated every week: not news of the week of its new date
        redated = dict(published_at="2026-11-12T16:00:00+00:00", first_seen_at="2026-11-03T06:39:00+00:00")
        self.assertIsNone(self.basis(redated))
        same_day = dict(published_at="2026-11-10T16:00:00+00:00", first_seen_at="2026-11-10T06:00:00+00:00")
        self.assertEqual(self.basis(same_day), "published")

    def test_late_arrivals_older_than_two_weeks_are_left_out(self):
        cutoff = datetime(2026, 11, 9, 9, 40, tzinfo=VN)
        seen = "2026-11-12T02:00:00+00:00"
        self.assertEqual(self.basis(dict(published_at="2026-10-27", first_seen_at=seen), cutoff), "late_arrival")
        self.assertIsNone(self.basis(dict(published_at="2026-10-25", first_seen_at=seen), cutoff))

    def test_reported_urls_reads_earlier_weekly_snapshots_only(self):
        import tempfile
        from pathlib import Path

        from weekly_window import reported_urls

        with tempfile.TemporaryDirectory() as folder:
            def write(name, rows):
                Path(folder, name).write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            write("items-2026-11-02_2026-11-08.jsonl", [dict(url="a"), dict(url="page", kind="baseline")])
            write("items-2026-11-09_2026-11-15.jsonl", [dict(url="this-week")])  # the week being exported
            write("items-2026-11-02_2026-11-08.research-extra.jsonl", [dict(url="extra")])
            self.assertEqual(reported_urls(folder, self.start), {"a"})


if __name__ == "__main__":
    unittest.main()
