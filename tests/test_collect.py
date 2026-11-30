import sqlite3
import unittest

from collect import connect, save, web_rows, pubmed_rows


class CollectorTest(unittest.TestCase):
    def test_shared_item_keeps_both_scopes(self):
        db = connect(":memory:")
        row = dict(url="https://example.org/p", title="A", kind="research", published_at=None)
        self.assertEqual(save(db, "one", "confinement", [row]), (1, 0))
        self.assertEqual(save(db, "two", "postpartum_care", [row]), (0, 0))
        self.assertEqual(db.execute("select count(*) from sightings").fetchone()[0], 2)
        self.assertEqual(save(db, "two", "postpartum_care", [dict(row, title="B")]), (0, 1))
        self.assertEqual(db.execute("select count(*) from revisions").fetchone()[0], 2)

    def test_listing_filters_paths_and_hosts(self):
        rows = web_rows(
            dict(url="https://example.org/news", kind="announcement", prefix="/news/"),
            '<a href="/news/launch">Launch</a><a href="https://other.org/news/x">X</a>',
        )
        self.assertEqual([row["url"] for row in rows], ["https://example.org/news/launch"])

    def test_pubmed_missing_date_stays_null(self):
        rows = pubmed_rows({"result": {"uids": ["42"], "42": {"title": "Paper"}}})
        self.assertIsNone(rows[0]["published_at"])
        self.assertTrue(rows[0]["url"].endswith("/42/"))


if __name__ == "__main__":
    unittest.main()
