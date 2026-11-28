"""Dashboard rebuilt 20/11/2026: data joins and the guards on manual runs (no process is started, no email sent)."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import dashboard_data as D
import dashboard_server as S


requires_weekly_reports = unittest.skipUnless(D.week_folders(), "Cần báo cáo tuần cục bộ")
requires_local_items = unittest.skipUnless((D.ROOT / "data" / "items.jsonl").is_file(), "Cần dữ liệu thu thập cục bộ")


class Data(unittest.TestCase):
    @requires_weekly_reports
    def test_weeks_prefer_official_runs(self):
        weeks = D.weeks()
        self.assertTrue(weeks)
        mondays = [w["monday"] for w in weeks]
        self.assertEqual(len(mondays), len(set(mondays)))
        if "2026-11-09" in mondays:
            self.assertEqual(next(w for w in weeks if w["monday"] == "2026-11-09")["kind"], "official")

    @requires_weekly_reports
    def test_overview_counts_match_the_report_rows(self):
        o = D.overview("latest")
        b = D.bundle(o["mondays"][0])
        in_file = next(k for k in o["kpis"] if k["id"] == "in_file")
        self.assertEqual(in_file["value"], len(b["stories"]))
        self.assertEqual(sum(x["value"] for x in o["dimensions"]), len(b["stories"]))
        self.assertEqual(sum(x["value"] for x in o["scopes"]), len(b["stories"]))
        for finding in o["findings"]:
            self.assertTrue(finding["note"])
            self.assertTrue(finding["filter"])

    @requires_weekly_reports
    def test_overview_trend_starts_in_september_unless_all_is_selected(self):
        self.assertTrue(all(row["start"] >= "2026-09-01" for row in D.overview("latest")["trend"]))
        self.assertTrue(all(row["month"] >= "2026-09" for row in D.overview("latest")["trend_months"]))
        self.assertIn("2026-03", [row["month"] for row in D.overview("all")["trend_months"]])

    def test_overview_trend_keeps_collection_without_a_report_and_clips_first_week(self):
        with TemporaryDirectory() as tmp:
            free, brave = (Path(tmp) / name for name in ("free", "brave"))
            free.mkdir()
            brave.mkdir()
            path = free / "items-2026-08-31_2026-09-06.jsonl"
            rows = [
                dict(url="https://example.com/aug", published_at="2026-08-31T08:00:00+07:00"),
                dict(url="https://example.com/sep", published_at="2026-08-31T17:00:00+00:00"),
            ]
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            path.with_suffix(".research-extra.jsonl").write_text(json.dumps({
                "url": "https://example.com/sep-research", "published_at": "2026-09-04",
            }) + "\n", encoding="utf-8")
            path.with_suffix(".manifest.json").write_text(json.dumps({
                "origin": "history_backfill", "window_until": "2026-09-07T00:00:00+07:00", "records": 2,
            }), encoding="utf-8")
            with mock.patch.object(D, "OVERVIEW_BACKFILL_DIRS", (free, brave), create=True):
                overview = D.overview("latest")
        week = next(row for row in overview["trend"] if row["monday"] == "2026-08-31")
        self.assertEqual((week["start"], week["collected"], week["in_file"]), ("2026-09-01", 2, None))
        month = next(row for row in overview["trend_months"] if row["month"] == "2026-09")
        self.assertEqual((month["collected"], month["collected_weeks"], month["in_file"]), (2, 1, None))

    def test_overview_hides_partial_collection_until_the_week_is_complete(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "items-2026-11-23_2026-11-28.jsonl"
            path.write_text('{"url":"https://example.com/partial"}\n', encoding="utf-8")
            path.with_suffix(".manifest.json").write_text(json.dumps({
                "origin": "history_backfill", "window_until": "2026-11-29T00:00:00+07:00", "records": 1,
            }), encoding="utf-8")
            with mock.patch.object(D, "OVERVIEW_BACKFILL_DIRS", (folder,)):
                for period in ("latest", "all"):
                    trend = D.overview(period)["trend"]
                    self.assertNotIn("2026-11-23", [row["monday"] for row in trend if row["in_file"] is None])

    @requires_weekly_reports
    def test_overview_collection_counts_duplicate_urls_once_across_snapshots(self):
        folder, _ = D.week_folder("2026-11-02")
        report_rows = D.snapshot_records(D.read_json(folder / "manifest.json"))
        duplicate = next(iter(report_rows.values()))["url"]
        with mock.patch.object(D, "_overview_backfill", return_value={
            "2026-11-02": {duplicate, "https://example.com/backfill-only"}
        }):
            trend = D.overview("latest")["trend"]
        week = next(row for row in trend if row["monday"] == "2026-11-02")
        self.assertEqual(week["collected"], len(report_rows) + 1)

    @requires_weekly_reports
    def test_overview_keeps_report_collection_totals_after_november_8(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "items-2026-11-09_2026-11-15.jsonl"
            path.write_text('{"url":"https://example.com/after-backfill-period"}\n', encoding="utf-8")
            path.with_suffix(".manifest.json").write_text(json.dumps({
                "origin": "history_backfill", "window_until": "2026-11-16T00:00:00+07:00", "records": 1,
            }), encoding="utf-8")
            with mock.patch.object(D, "OVERVIEW_BACKFILL_DIRS", (folder,)):
                row = next(r for r in D.overview("latest")["trend"] if r["monday"] == "2026-11-09")
        self.assertEqual(row["collected"], D.bundle("2026-11-09")["meta"]["collected"])

    @requires_weekly_reports
    def test_overview_counts_successful_mail_by_vietnam_send_date(self):
        stamps = [
            "2026-11-15T17:00:00+00:00",
            "2026-11-22T16:59:59+00:00",
            "2026-11-22T17:00:00+00:00",
            "2026-11-15T16:59:59+00:00",
        ]
        with mock.patch("delivery.delivery_history", return_value=stamps):
            cards = D.overview("week:2026-11-16")["kpis"]
            self.assertEqual(cards[-1]["id"], "mail_sent")
            self.assertEqual((cards[-1]["value"], cards[-1]["prev"]), (2, 1))
            month = D.overview("month:2026-11")["kpis"][-1]
            self.assertEqual((month["value"], month["prev"]), (4, 0))
            self.assertEqual(D.overview("all")["kpis"][-1]["value"], 4)

    @requires_weekly_reports
    def test_every_story_carries_its_evidence(self):
        b = D.bundle(D.periods()["latest"])
        for s in b["stories"][:20]:
            self.assertTrue(s["url"].startswith("http"))
            self.assertIn("route_reason", s["evidence"])
            self.assertIn(s["scope_kind"], D.SCOPE_KINDS + ("Chưa rõ",))

    def test_scope_kind_slices_do_not_overlap(self):
        self.assertEqual(D.scope_kind(["Ở cữ", "Chăm sóc sau sinh"]), "Cả hai")
        self.assertEqual(D.scope_kind(["Ở cữ"]), "Chỉ ở cữ")
        self.assertEqual(D.scope_kind(["Chăm sóc sau sinh"]), "Chỉ chăm sóc sau sinh")
        self.assertEqual(D.scope_kind([]), "Chưa rõ")  # was counted as postpartum-only before 25/11

    @requires_local_items
    def test_articles_carry_a_scope_and_say_where_it_came_from(self):
        rows = D.articles()["rows"]
        for r in rows:
            self.assertIn(r["scope_basis"], ("report", "query"))
            self.assertEqual(r["scope_kind"], D.scope_kind(r["scopes"]))
            if r["report"]:
                self.assertEqual(r["scope_basis"], "report")
        self.assertTrue(any(r["scope_kind"] == "Cả hai" for r in rows))

    @requires_weekly_reports
    def test_bad_period_is_rejected(self):
        with self.assertRaises(ValueError):
            D.overview("decade:2020")
        with self.assertRaises(FileNotFoundError):
            D.overview("week:1999-01-04")


class Bottlenecks(unittest.TestCase):
    @requires_local_items
    def test_every_page_names_where_and_why_with_evidence(self):
        for page in ("overview", "report", "sources", "articles", "accounts", "schedules", "runs", "history"):
            b = D.bottlenecks(page)
            for item in b["items"]:
                self.assertIn(item["level"], ("bad", "warn", "good"))
                self.assertTrue(item["where"] and item["why"] and item["evidence"])
        with self.assertRaises(ValueError):
            D.bottlenecks("nowhere")


class Billing(unittest.TestCase):
    def test_paid_and_free_routes(self):
        self.assertEqual(D.billing_of({"mode": "apify_threads", "token_env": "BC53_APIFY_TOKEN_2"}), ("paid", "Apify · tài khoản 2"))
        self.assertEqual(D.billing_of({"mode": "tikhub_tiktok"})[0], "paid")
        self.assertEqual(D.billing_of({"mode": "tikhub_tiktok", "access": "restricted"})[0], "inactive")
        self.assertEqual(D.billing_of({"mode": "brave_web"})[0], "free")
        self.assertEqual(D.billing_of({"mode": "rss"}), ("free", None))
        self.assertEqual(D.billing_of({"mode": "youtube_search"})[0], "free")


class Trending(unittest.TestCase):
    def test_themes_come_from_vietnamese_text(self):
        self.assertIn("centres", D.themes_of({"title": "Seoul mở trung tâm ở cữ công lập", "summary": ""}))
        self.assertIn("public", D.themes_of({"title": "Seoul mở trung tâm ở cữ công lập", "summary": ""}))
        self.assertNotIn("price", D.themes_of({"title": "Bài viết đánh giá dịch vụ", "summary": ""}))

    @requires_weekly_reports
    def test_weekly_trends_compare_with_earlier_weeks(self):
        t = D.trends()
        self.assertTrue(t["themes"])
        self.assertTrue(all(w < t["week"] for w in t["base_weeks"]))
        for r in t["themes"]:
            self.assertEqual(r["count"] > 0, bool(r["top"]))

    @requires_weekly_reports
    def test_profile_keeps_only_cited_input_stories(self):
        country = D.country_trends()["countries"][0]["name"]
        items, _ = D._profile_inputs(country)
        good = items[0]["id"][:10]
        answer = {"overview": "x", "gaps": "y", "sections": [{"name": D.PROFILE_SECTIONS[0], "points": [
            {"text": "có nguồn", "sources": [good, "khongcoid00"]}, {"text": "không nguồn", "sources": ["khongcoid00"]}]}]}
        fake = mock.MagicMock()
        fake.return_value.ask.return_value = answer
        fake.return_value.calls = []
        with mock.patch("luna.Luna", fake), mock.patch.object(D, "_save_profile") as save:
            try:
                D.build_country_profile(country)
            except Exception:  # noqa: BLE001 - only the saved entry matters here
                pass
        entry = save.call_args[0][1]
        points = entry["sections"][0]["points"]
        self.assertEqual([p["text"] for p in points], ["có nguồn"])
        self.assertEqual(points[0]["sources"], [items[0]["id"]])


class CollectionTimeline(unittest.TestCase):
    def test_combines_overlapping_routes_and_preserves_gaps(self):
        origin = D._parse_ts("2026-11-25T03:00:00Z")

        def span(a, b, platform):
            return origin + D.timedelta(seconds=a), origin + D.timedelta(seconds=b), platform

        length, lanes = D._collection_timeline(origin, [
            span(7, 10, "YouTube"), span(1, 5, "Bing"), span(-1, 2, "YouTube"),
            span(1.5, 3, "YouTube"), span(2, 2, "No duration"),
        ])
        self.assertEqual(length, 10)
        self.assertEqual(lanes, {"YouTube": [[0, 3], [7, 10]], "Bing": [[1, 5]]})
        self.assertEqual(D._collection_timeline(origin, []), (0, {}))


class Pipeline(unittest.TestCase):
    @requires_weekly_reports
    def test_compact_pipeline_omits_historical_guide_and_paid_accounts(self):
        with mock.patch.object(D, "_pipeline_summary") as totals:
            result = D.pipeline(compact=True)
        totals.assert_not_called()
        self.assertEqual(len(result["stages"]), 8)
        self.assertTrue(all(stage["results"] and "compare" not in stage for stage in result["stages"]))
        for stage in result["stages"]:
            self.assertIn(len(stage["comparison"]), (2, 3))
            self.assertTrue(all(method and metric and cost for method, _, metric, cost in stage["comparison"]))

    @requires_weekly_reports
    def test_pipeline_summary_uses_snapshot_and_missing_summary_cells(self):
        with mock.patch.object(D, "apify_accounts", return_value={}):
            result = D.pipeline()
        stages = {stage["key"]: dict(stage["card"]["results"]) for stage in result["stages"]}
        effect = result["summary"]["effect"]
        self.assertEqual(effect["funnel"][0]["value"], int(stages["snapshot"]["Bài trong bản chốt tuần"]))
        hidden = sum(row["summary"] == D.MISSING for row in D.bundle(result["week"])["stories"])
        self.assertEqual(stages["write"]["Tóm tắt không hiển thị"], str(hidden))
        self.assertEqual(D.bottlenecks("pipeline")["items"], [])

    def test_pipeline_elapsed_counts_first_send_batch_and_excludes_resends(self):
        week = "2020-11-16"
        spans = [
            ("2020-11-24T11:00:00+07:00", "2020-11-24T11:59:00+07:00"),
            ("2020-11-25T10:28:38.9046215+07:00", "2020-11-25T10:50:08.2662047+07:00"),
            ("2020-11-26T10:00:00+07:00", "2020-11-26T10:15:00+07:00"),
        ]
        first_send = dict(kind="report", window=week, started="2020-11-25T11:24:54+07:00",
                          finished="2020-11-25T11:25:11.9604634+07:00")
        mail = ["2020-11-25T04:25:00.915739+00:00", "2020-11-25T04:25:11.878665+00:00",
                "2020-11-26T15:33:27.227399+00:00"]
        with mock.patch("delivery.delivery_history", return_value=mail) as history:
            value, source = D._pipeline_elapsed_to_send(week, spans, [first_send])
            self.assertEqual(value, "56 phút 33 giây")
            self.assertIn("2 mail", source)
            history.assert_called_once_with(run_id=f"weekly-{week}")
            self.assertEqual(D._pipeline_elapsed_to_send(week, spans, [])[0], "56 phút 22 giây")
        with mock.patch("delivery.delivery_history", return_value=[]):
            self.assertEqual(D._pipeline_elapsed_to_send(week, spans, [first_send])[0], "—")

    def test_pipeline_apify_cost_keeps_week_windows_and_unknown_charges_separate(self):
        spans = [("2026-11-25T03:28:38+00:00", "2026-11-25T03:50:08+00:00")]
        runs = [
            dict(started="2026-11-25T03:28:38Z", usd=0.475, actor="apify/facebook-search-scraper", status="SUCCEEDED"),
            dict(started="2026-11-25T03:48:01Z", usd=0.6279, actor="apify/instagram-hashtag-scraper", status="SUCCEEDED"),
            dict(started="2026-11-25T03:50:09Z", usd=1, actor="apify/instagram-hashtag-scraper", status="SUCCEEDED"),
            dict(started="2026-11-25T03:45:01Z", usd=10, actor="other/unrelated", status="SUCCEEDED"),
        ]
        keys = D.APIFY_ACCOUNTS
        accounts = {keys[0]: dict(runs=runs), keys[1]: dict(runs=[])}
        cost, count = D._pipeline_apify_cost(spans, accounts)
        self.assertEqual((str(cost), count), ("1.1029", 2))
        self.assertEqual(D._pipeline_apify_cost(spans, {keys[0]: accounts[keys[0]]}), (None, 0))
        runs[0]["usd"] = None
        self.assertEqual(D._pipeline_apify_cost(spans, accounts), (None, 2))

    def test_pipeline_guide_reads_only_its_section_and_escapes_text(self):
        markdown = "# Slides\n\nNội dung khác\n\n#### Pipeline\n\n##### Thu thập\n\nKiểm tra <nguồn>.\n\n## Tài liệu đối chiếu\n\nTài liệu khác"
        rendered = S.pipeline_guide_html(markdown)
        self.assertIn("<h2>Thu thập</h2>", rendered)
        self.assertIn("Kiểm tra &lt;nguồn&gt;.", rendered)
        self.assertNotIn("Nội dung khác", rendered)
        self.assertNotIn("Tài liệu khác", rendered)

    @requires_weekly_reports
    def test_every_stage_has_method_steps_results_and_sourced_comparisons(self):
        data = D.pipeline()
        self.assertTrue(data["summary"]["effect"]["funnel"])
        stages = data["stages"]
        self.assertEqual(len(stages), 8)
        for st in stages:
            card = st["card"]
            self.assertTrue(card["method"] and card["input"] and card["output"] and card["results"])
            self.assertIn(len(card["comparison"]), (2, 3))
            self.assertEqual(sum(status == "current" for _, status, _, _ in card["comparison"]), 1)
            self.assertTrue(st["method"] and st["steps"] and st["results"] and st["result_source"])
            self.assertTrue(any(a["status"] == "current" for a in st["compare"]), st["name"])
            for a in st["compare"]:
                self.assertTrue(a["source"])


class ManualRuns(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(S.subprocess, "Popen")
        self.popen = patcher.start()
        self.addCleanup(patcher.stop)
        people = [{"email": "a@gmail.com", "enabled": True}, {"email": "b@gmail.com", "enabled": False}]
        p2 = mock.patch.object(S, "recipient_settings", return_value=people)
        p2.start()
        self.addCleanup(p2.stop)

    def test_week_must_be_a_monday(self):
        with self.assertRaises(ValueError):
            S.launch_job({"kind": "build", "week": "2026-11-10"})
        with self.assertRaises(ValueError):
            S.launch_job({"kind": "deploy", "week": "2026-11-09"})
        self.popen.assert_not_called()

    def test_send_needs_confirmation_and_the_exact_recipients(self):
        week = D.periods()["latest"]
        with self.assertRaises(ValueError):
            S.launch_job({"kind": "send", "week": week})
        with self.assertRaises(ValueError):
            S.launch_job({"kind": "send", "week": week, "confirm": True, "recipients": ["a@gmail.com", "b@gmail.com"]})
        with self.assertRaises(ValueError):
            S.launch_job({"kind": "send", "week": "2026-03-02", "confirm": True, "recipients": ["a@gmail.com"]})
        self.popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
