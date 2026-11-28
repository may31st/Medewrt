"""Sự cố 26/11/2026: dựng lại một tuần đã gửi không được loại chính tin của tuần đó ("published_before")."""
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import delivery
import weekly_report as W


class PublishedWeeks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "delivery.sqlite3"
        self.patch = mock.patch.object(delivery, "DATABASE", self.db_path)
        self.patch.start()
        with closing(delivery.connect(self.db_path)) as db, db:
            db.executemany("INSERT INTO published_items VALUES (?)", [("a",), ("b",), ("c",)])
            db.executemany("INSERT INTO published_weeks VALUES (?, ?)", [("a", "2026-11-09"), ("b", "2026-11-16"), ("c", "2026-11-16")])

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_rebuilding_a_sent_week_keeps_its_own_items(self):
        self.assertEqual(W.history_ids(), {"a", "b", "c"})                       # tuần mới: mọi tin đã gửi đều là lịch sử
        self.assertEqual(W.history_ids(exclude_week="2026-11-16"), {"a"})        # dựng lại tuần 16/11: chỉ tin tuần 09/11
        from datetime import date
        self.assertEqual(W.history_ids(exclude_week=date(2026, 11, 9)), {"b", "c"})  # build() truyền date

    def test_send_records_the_week(self):
        import report_operations as R
        sent = []

        class Smtp:
            def send_message(self, message):
                sent.append(message["To"])
        original = b"Subject: BC53\r\nFrom: x@gmail.com\r\nTo: y@gmail.com\r\n\r\nbody"
        with closing(delivery.connect(self.db_path)) as db:
            R.send_one(db, Smtp(), "weekly-2026-11-23", "r@gmail.com", original, [("d",), ("e",)])
            weeks = dict(db.execute("SELECT item_id, week FROM published_weeks WHERE item_id IN ('d','e')"))
        self.assertEqual(sent, ["r@gmail.com"])
        self.assertEqual(weeks, {"d": "2026-11-23", "e": "2026-11-23"})


if __name__ == "__main__":
    unittest.main()
