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


if __name__ == "__main__":
    unittest.main()
