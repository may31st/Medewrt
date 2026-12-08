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

    def test_newest_revision_lookup_uses_index(self):
        db = connect(":memory:")
        plan = " ".join(r[3] for r in db.execute(
            "EXPLAIN QUERY PLAN SELECT r.url FROM revisions r WHERE r.id=(SELECT max(id) FROM revisions WHERE url=r.url)"))
        self.assertIn("revisions_url_id", plan)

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


class CurlCommandTest(unittest.TestCase):
    def test_uses_plain_curl_when_curl_exe_is_missing(self):
        from unittest import mock
        import collect
        found = {"curl": "/usr/bin/curl"}
        with mock.patch.object(collect.shutil, "which", side_effect=found.get):
            self.assertEqual(collect.curl_command(), "/usr/bin/curl")
        found = {"curl.exe": r"C:\Windows\System32\curl.exe", "curl": "x"}
        with mock.patch.object(collect.shutil, "which", side_effect=found.get):
            self.assertTrue(collect.curl_command().endswith("curl.exe"))


if __name__ == "__main__":
    unittest.main()
