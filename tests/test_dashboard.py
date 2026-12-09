"""Dashboard rebuilt 20/11/2026: data joins and the guards on manual runs (no process is started, no email sent)."""
import json
import sqlite3
import unittest
from contextlib import closing, nullcontext
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import country_catalog as catalog
import dashboard_data as D
import dashboard_server as S


def test_reviewed_sjf_promotes_verified_story_and_retains_duplicate_lead():
    base = ["repaired", "duplicate", "lead", "unchecked"]
    released = ["lead", "repaired", "duplicate", "unchecked"]
    released_inputs = {
        item: dict(title="Gói chăm sóc sau sinh", summary=D.MISSING if item != "lead" else "Mở trung tâm.",
                   country=None, evidence="excerpt")
        for item in base
    }
    stories = [
        dict(id=item, summary=D.MISSING if item == "unchecked" else "Mở trung tâm.", country_code="KR",
             evidence={"duplicate_of": "lead" if item == "duplicate" else None, "scores": {"SJ": 3 - base.index(item) / 10}})
        for item in released
    ]
    assert D._reviewed_sjf(stories, released_inputs, {"SJ": base, "SJF": released}) == [
        "repaired", "lead", "duplicate", "unchecked",
    ]
    assert D._reviewed_sjf(stories, released_inputs, {"SJ": base, "SJF": base}) is None


requires_weekly_reports = unittest.skipUnless(D.week_folders(), "Cần báo cáo tuần cục bộ")
requires_local_items = unittest.skipUnless((D.ROOT / "data" / "items.jsonl").is_file(), "Cần dữ liệu thu thập cục bộ")


class RunHistory(unittest.TestCase):
    def test_latest_week_shows_full_collection_and_can_select_retry_or_older_week(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.object(D, "ROOT", root))
        self.enterContext(mock.patch.object(D, "_cache", {}))
        self.enterContext(mock.patch.object(D, "weeks", return_value=[]))
        logs = root / "data" / "logs"
        logs.mkdir(parents=True)
        (root / "sources.json").write_text("{}", encoding="utf-8")
        (logs / "weekly-2026-11-25.log").write_text(
            "START window=2026-11-16..2026-11-22 2026-11-25T10:00:00+07:00\n"
            "COLLECT exit=0\nDONE export_exit=0 2026-11-25T10:20:00+07:00\n", encoding="utf-8")
        (logs / "collection-recovery-2026-11-30.log").write_text(
            "START window=2026-11-23..2026-11-29 2026-11-30T07:15:00+07:00\n"
            'MEASURE {"key":"collect","week":"2026-11-23","started":"2026-11-30T07:16:00+07:00",'
            '"finished":"2026-11-30T07:25:00+07:00","ms":540000,"exit":1}\n'
            "DONE exit=1 2026-11-30T07:33:00+07:00\n", encoding="utf-8")
        retry_start = "2026-11-30T10:05:00+07:00"
        (logs / "collection-retry-13-2026-11-30.log").write_text(
            f"START scope=routes window=2026-11-23..2026-11-29 {retry_start}\n"
            "DONE exit=1 2026-11-30T10:06:00+07:00\n", encoding="utf-8")
        with closing(sqlite3.connect(root / "data" / "collection.sqlite3")) as db, db:
            db.execute("CREATE TABLE runs(source_id, status, found, added, duration_ms, detail, observed_at)")
            db.executemany("INSERT INTO runs VALUES ('RSS-test','ok',?, ?, 1000, '',?)",
                           [(10, 8, "2026-11-25T03:05:00+00:00"),
                            (20, 15, "2026-11-30T00:20:00+00:00"),
                            (99, 99, "2026-11-30T00:26:00+00:00"),
                            (3, 2, "2026-11-30T03:05:45+00:00")])

        latest = D.run_history_view()
        self.assertEqual(latest["weeks"], ["2026-11-23", "2026-11-16"])
        self.assertEqual(latest["week"], "2026-11-23")
        self.assertEqual(latest["profile"]["run"]["added"], 15)
        self.assertEqual(latest["profile"]["run"]["collection_minutes"], 9)
        self.assertEqual(latest["profile"]["run"]["steps"]["collect"], 1)
        self.assertEqual(D.run_history_view("2026-11-23", retry_start)["profile"]["run"]["added"], 2)
        self.assertEqual(D.run_history_view("2026-11-16")["profile"]["run"]["added"], 8)
        self.assertEqual(D.collection_profile(report_week="2026-11-23")["run"]["added"], 15)
        self.assertIsNone(D.run_history_view(all_weeks=True)["week"])

    def test_model_cost_follows_report_period_even_when_built_later(self):
        costs = [dict(monday="2026-11-23", built_at="2026-11-30T02:57:51+00:00", jev=0.192797, luna=0.456148)]
        with mock.patch.object(D, "run_history", return_value=dict(runs=[], costs=costs)), \
             mock.patch.object(D, "weeks", return_value=[dict(monday="2026-11-23")]):
            view = D.run_history_view()
        self.assertEqual(view["week"], "2026-11-23")
        self.assertEqual(view["costs"], costs)

    def test_pipeline_uses_selected_build_and_snapshot_measurement(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        snapshot = root / "items.jsonl"
        snapshot.touch()
        snapshot.with_suffix(".manifest.json").write_text('{"snapshot_at":"2026-11-30T00:31:00+00:00"}', encoding="utf-8")
        cut = dict(key="snapshot", started="2026-11-30T00:30:00+00:00", finished="2026-11-30T00:32:00+00:00",
                   ms=120000, exit=0)
        first = dict(key="send", started="2026-11-30T03:00:00+00:00", finished="2026-11-30T03:00:05+00:00",
                     ms=5000, exit=0, sent=5)
        resend = dict(first, started="2026-11-30T04:00:00+00:00", finished="2026-11-30T04:00:10+00:00", ms=10000)
        with mock.patch.object(D, "ROOT", root), mock.patch.object(D, "run_history", return_value=dict(runs=[
            dict(report_week="2026-11-16", measurements=dict(snapshot=dict(cut, ms=1000))),
            dict(report_week="2026-11-23", measurements=dict(send=resend)),
            dict(report_week="2026-11-23", measurements=dict(snapshot=cut, send=first)),
        ])), mock.patch("delivery.delivery_history", return_value=["2026-11-30T03:00:01+00:00"]):
            timing = D._pipeline_timing("2026-11-23", dict(stage_ms=dict(screen=2000, export=300)), None, snapshot)
        self.assertEqual(timing["stages"], {"snapshot": "2 phút 00 giây", "screen": "2 giây",
                                            "deliver": "Xuất 300 ms · Gửi 5 giây"})


class ReportEmail(unittest.TestCase):
    week = "2026-11-16"

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = root / self.week
        self.folder.mkdir()
        self.enterContext(mock.patch.object(D, "week_folder", return_value=(self.folder, "official")))
        self.path = self.folder / "BC53.eml"
        self.write_original()

    def write_original(self, attachment=b"Excel ban dau", html=True):
        message = EmailMessage()
        message["Subject"] = "Báo cáo tuần"
        message.set_content("Nội dung tự động")
        if html:
            message.add_alternative("<p>Nội dung tự động</p>", subtype="html")
        message.add_attachment(attachment, maintype="application", subtype="octet-stream", filename="BC53.xlsx")
        self.path.write_bytes(message.as_bytes())

    def save(self, subject, body, p=None):
        return D.save_email(self.week, subject, body, (p or D.email_preview(self.week))["revision"])

    def message(self):
        import report_email
        return BytesParser(policy=policy.default).parsebytes(report_email.read(self.folder))

    def test_edits_survive_reload_and_match_both_mime_parts_with_same_attachment(self):
        original = self.path.read_bytes()
        body = "Dòng mới\n\n<b>Văn bản</b> https://example.test/tin?a=1&b=2"
        saved = self.save("Tiêu đề mới", body)
        self.assertEqual(saved, D.email_preview(self.week))
        self.assertEqual(saved["body"], body)
        self.assertEqual(self.path.read_bytes(), original)
        message = self.message()
        self.assertEqual(str(message["Subject"]), "Tiêu đề mới")
        self.assertEqual(message.get_body(("plain",)).get_content().strip(), body)
        html = message.get_body(("html",)).get_content()
        self.assertIn("&lt;b&gt;Văn bản&lt;/b&gt;", html)
        self.assertIn('href="https://example.test/tin?a=1&amp;b=2"', html)
        self.assertNotIn("Nội dung tự động", html)
        self.assertEqual(next(message.iter_attachments()).get_payload(decode=True), b"Excel ban dau")

    def test_subject_only_preserves_html_and_edited_body_survives_report_rebuild(self):
        self.save("Tiêu đề mới", "Nội dung tự động")
        self.assertEqual(self.message().get_body(("html",)).get_content().strip(), "<p>Nội dung tự động</p>")
        self.save("Tiêu đề mới", "Nội dung chỉnh sửa")
        self.write_original(b"Excel moi")
        message = self.message()
        self.assertEqual(message.get_body(("plain",)).get_content().strip(), "Nội dung chỉnh sửa")
        self.assertEqual(next(message.iter_attachments()).get_payload(decode=True), b"Excel moi")

    def test_generated_email_keeps_header_and_table_when_body_is_edited(self):
        from datetime import date
        import weekly_report as report

        row = dict(title="Tin gốc", summary="Tóm tắt gốc", url="https://example.test/article")
        generated = report.compose_email(date.fromisoformat(self.week), [row], {}, b"Excel")
        self.path.write_bytes(generated.as_bytes())
        original = D.email_preview(self.week)
        body = original["body"].removesuffix(report.AUTO_NOTE).rstrip()
        self.save(original["subject"], body, original)
        html = self.message().get_body(("html",)).get_content()
        self.assertIn('class="bc-num"', html)
        self.assertIn("MEDIREPORT · BÁO CÁO TUẦN", html)
        self.assertNotIn(report.AUTO_NOTE, html)

        body = body.replace("Tóm tắt gốc", "Tóm tắt đã sửa <b>")
        self.save(original["subject"], body)
        outgoing = self.message()
        html = outgoing.get_body(("html",)).get_content()
        self.assertIn("MEDIREPORT · BÁO CÁO TUẦN", html)
        self.assertIn("<table", html)
        self.assertIn("Tóm tắt đã sửa &lt;b&gt;", html)
        self.assertNotIn("Tóm tắt gốc", html)
        self.assertEqual(outgoing.get_body(("plain",)).get_content().strip(), body)

    def test_old_plain_email_stays_plain(self):
        self.write_original(html=False)
        self.save("Tiêu đề mới", "Nội dung mới")
        message = self.message()
        self.assertIsNone(message.get_body(("html",)))
        self.assertEqual(message.get_body(("plain",)).get_content().strip(), "Nội dung mới")

    def test_stale_or_invalid_edits_never_overwrite_saved_email(self):
        old = D.email_preview(self.week)
        saved = self.save("Tiêu đề mới", "Nội dung mới", old)
        with self.assertRaisesRegex(ValueError, "thay đổi"):
            self.save("Tiêu đề khác", "Nội dung khác", old)
        with self.assertRaisesRegex(ValueError, "Tiêu đề"):
            self.save("Tiêu đề\nDòng khác", "Nội dung hợp lệ", saved)
        with self.assertRaisesRegex(ValueError, "Nội dung"):
            self.save("Tiêu đề hợp lệ", "\n \t", saved)
        self.assertEqual(D.email_preview(self.week), saved)

    def test_weekly_send_uses_edited_email_with_mock_delivery(self):
        import weekly_report as report
        self.save("Tiêu đề gửi", "Nội dung gửi")
        (self.folder / "BC53.xlsx").write_bytes(b"Excel dinh dang moi")
        (self.folder / "manifest.json").write_text("{}", encoding="utf-8")
        (self.folder / "decisions.json").write_text("[]", encoding="utf-8")
        with (mock.patch.object(report, "OUT", self.folder.parent),
              mock.patch("sys.argv", ["weekly_report.py", "send", "--week", self.week]),
              mock.patch.object(report.telemetry, "configure"),
              mock.patch.object(report.telemetry, "run", return_value=nullcontext()),
              mock.patch("report_operations.deliver", return_value={}) as deliver):
            report.main()
        self.assertEqual(deliver.call_args.args[0], "weekly-" + self.week)
        outgoing = BytesParser(policy=policy.default).parsebytes(deliver.call_args.args[1])
        self.assertEqual(str(outgoing["Subject"]), "Tiêu đề gửi")
        self.assertEqual(outgoing.get_body(("plain",)).get_content().strip(), "Nội dung gửi")
        self.assertEqual(next(outgoing.iter_attachments()).get_payload(decode=True), b"Excel dinh dang moi")

    def test_unedited_email_uses_current_workbook_without_rewriting_saved_email(self):
        original = self.path.read_bytes()
        (self.folder / "BC53.xlsx").write_bytes(b"Excel dinh dang moi")

        message = self.message()

        self.assertEqual(next(message.iter_attachments()).get_payload(decode=True), b"Excel dinh dang moi")
        self.assertEqual(message.get_body(("html",)).get_content().strip(), "<p>Nội dung tự động</p>")
        self.assertEqual(self.path.read_bytes(), original)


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
        b = D.bundle(o["mondays"][0], analysis=True)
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
        overview = D.overview("all")
        self.assertIn("2026-03", [row["month"] for row in overview["trend_months"]])
        expected = [(week, story["id"]) for week in overview["mondays"][:3]
                    for story in D.bundle(week, analysis=True)["stories"][:1]]
        self.assertEqual([(story["week"], story["id"]) for story in overview["top"]], expected)

    def test_history_rebuild_wins_over_analysis_replay(self):
        week = "2026-10-26"
        files = ("manifest.json", "decisions.json", "BC53.xlsx")
        with TemporaryDirectory() as tmp:
            reports = Path(tmp)
            for name in (D.HISTORY_REBUILD, "backcut-v3", "weekly-analysis"):
                folder = reports / name / week
                folder.mkdir(parents=True)
                for f in files:
                    (folder / f).write_text("{}", encoding="utf-8")
            with mock.patch.object(D, "REPORTS", reports):
                self.assertEqual(D.week_folder(week)[0], reports / D.HISTORY_REBUILD / week)
                self.assertIsNone(D.analysis_week_folder(week))
                (reports / D.HISTORY_REBUILD / week / "BC53.xlsx").unlink()
                self.assertEqual(D.analysis_week_folder(week), reports / "weekly-analysis" / week)

    def test_sent_week_shows_history_rebuild_as_its_replay(self):
        week = "2026-11-02"
        files = ("manifest.json", "decisions.json", "BC53.xlsx")
        with TemporaryDirectory() as tmp:
            reports = Path(tmp)
            for name in ("weekly", D.HISTORY_REBUILD, "weekly-analysis"):
                folder = reports / name / week
                folder.mkdir(parents=True)
                for f in files:
                    (folder / f).write_text("{}", encoding="utf-8")
            with mock.patch.object(D, "REPORTS", reports):
                self.assertEqual(D.week_folder(week), (reports / "weekly" / week, "official"))
                self.assertEqual(D.analysis_week_folder(week), reports / D.HISTORY_REBUILD / week)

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
            # The real 31/08 rebuild must not stand in for the "no report" week this test needs.
            sources = tuple(s for s in D.WEEK_SOURCES if s[0] != "dashboard-history-2026-09-01")
            with mock.patch.object(D, "OVERVIEW_BACKFILL_DIRS", (free, brave), create=True), \
                    mock.patch.object(D, "WEEK_SOURCES", sources):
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
        # Every report version of the week counts (the sent one and the rebuild shown since 08/12/2026).
        report_urls = D._week_report_urls("2026-11-02")
        self.assertTrue({r["url"] for r in report_rows.values()} <= report_urls)
        self.assertEqual(week["collected"], len(report_urls) + 1)

    def test_every_page_has_a_bottleneck_answer(self):
        # app.js asks /api/bottlenecks for every page it opens; a page missing here answered 400 (review, 08/12).
        import re
        html = (D.ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
        pages = set(re.findall(r'data-page="([a-z]+)"', html))
        self.assertIn("review", pages)
        with mock.patch.object(D, "periods", return_value={"latest": None, "weeks": [], "months": []}):
            for page in sorted(pages):
                try:
                    D.bottlenecks(page)
                except ValueError:
                    self.fail(f"bottlenecks has no entry for page {page}")
                except Exception:  # noqa: BLE001 - only the page list is under test here
                    pass

    def test_week_across_overview_start_belongs_to_september(self):
        self.assertEqual(D._overview_start("2026-08-31"), "2026-09-01")
        self.assertEqual(D._overview_start("2026-09-07"), "2026-09-07")
        self.assertEqual(D._overview_start("2026-08-24"), "2026-08-24")
        listed = [dict(monday="2026-09-07", kind="rebuilt"), dict(monday="2026-08-31", kind="rebuilt")]
        with mock.patch.object(D, "weeks", return_value=listed):
            self.assertEqual(D.periods()["months"], ["2026-09"])
            self.assertEqual(D._period("month:2026-09")[0], ["2026-09-07", "2026-08-31"])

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
        self.assertEqual(D.billing_of({"mode": "apify_threads", "token_env": "BC53_APIFY_TOKEN_2"}), ("paid", "Apify"))
        total = D.apify_total({"a": dict(used=1.0, ceiling=4.5, plan=5.0, cycle_end="2026-12-18T23:59:59Z"),
                               "b": dict(used=0.5, ceiling=4.5, plan=5.0, cycle_end="2026-12-31T23:59:59Z"),
                               "c": dict(error="không đọc được Apify")})
        self.assertEqual((total["name"], total["used"], total["ceiling"], total["cycle_end"]), ("Apify", 1.5, 9.0, "2026-12-18T23:59:59Z"))
        self.assertEqual(D.billing_of({"mode": "apify_tiktok", "access": "restricted"}), ("paid", "Apify"))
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

class CountryCatalog(unittest.TestCase):
    country = "Nước thử"
    policy = D.PROFILE_SECTIONS[1]

    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.enterContext(mock.patch.object(D, "PROFILE_PATH", Path(tmp) / "profiles.json"))
        self.stories = [
            self.story("old-a", "2026-09-07", "Seoul", "Đang áp dụng"),
            self.story("old-b", "2026-09-07", "Busan", "Đang áp dụng"),
            self.story("old-product", "2026-09-07", "Hãng A", "Đã công bố", product=True),
        ]
        self.enterContext(mock.patch.object(D, "_all_stories", return_value=self.stories))
        self.enterContext(mock.patch("luna.Luna", side_effect=AssertionError("Hồ sơ phải xử lý cục bộ")))

    def story(self, key, week, scope, state, *, product=False):
        title = "Máy hút sữa MomPlus" if product else "Chương trình Hỗ trợ Mẹ"
        name = "Tên sản phẩm" if product else "Tên chương trình"
        qualifier = "Nhà sản xuất" if product else "Địa phương"
        specs = f"{name}: {title}\n{qualifier}: {scope}\nTrạng thái: {state}" if scope else ""
        return dict(id=key, country=self.country, week=week, published=week, score=1, title=title,
                    summary=f"{title} thuộc {scope}. Nội dung được ghi nhận là {state}.",
                    themes=["pump"] if product else ["policy"], specifications=specs, scopes=[],
                    dimension=D.DIMENSIONS[2 if product else 3], rank=1, url=f"https://example.test/{key}")

    def build(self, review=None):
        return D.build_country_profile(self.country, review=review)["profile"]

    def points(self, profile):
        return next(sec["points"] for sec in profile["sections"] if sec["name"] == self.policy)

    def test_centre_rules_skip_generic_names_and_read_calls_as_proposals(self):
        def first(title):
            story = dict(id="x", title=title, specifications="", summary="s", dimension="Dịch vụ mới", themes=[],
                         week="2026-11-09", published="2026-11-10")
            c = next(catalog._candidates(story))
            return c["section"], c["name"], c["context"], c["status"]

        self.assertEqual(first("Nghị viên Lee Sun-hwa kêu gọi mở trung tâm ở cữ công lập tại Gwangju"),
                         (catalog.POLICY, "Trung tâm ở cữ công lập", "Địa phương: Gwangju", "Đề xuất"))
        self.assertEqual(first("Sản phụ kể trải nghiệm ở trung tâm ở cữ La Henne ở Pyeongtaek")[:3],
                         (catalog.SERVICES, "La Henne", "Địa phương: Pyeongtaek"))
        self.assertEqual(first("Mẹ bỉm ở trung tâm ở cữ công lập ở Busan")[1], "")

    def test_picker_counts_use_profile_stories(self):
        page = D.country_profile(self.country)
        self.assertEqual(page["choices"], [{"name": self.country, "total": 3}])
        self.assertEqual(page["choices"][0]["total"], page["stats"]["total"])

    def test_only_admin_may_edit_profile(self):
        from email.message import Message
        from io import BytesIO
        from types import SimpleNamespace

        def send(role):
            handler = object.__new__(S.Dashboard)
            body = json.dumps({"country": self.country}).encode()
            handler.path, handler.rfile = "/api/profile", BytesIO(body)
            handler.headers = Message()
            for key, value in (("Host", "localhost:8768"), ("Origin", "http://localhost:8768"),
                               ("Content-Type", "application/json"), ("Content-Length", str(len(body)))):
                handler.headers[key] = value
            handler.server = SimpleNamespace(server_port=8768)
            handler.guard = lambda *_: {"role": role}
            captured = []
            handler.send_json = lambda payload, status=200, headers=(): captured.append(status)
            handler.do_POST()
            return captured[0]

        self.assertEqual(send("staff"), 403)
        self.assertFalse(D.PROFILE_PATH.exists())
        self.assertEqual(send("admin"), 200)
        self.assertTrue(D.PROFILE_PATH.exists())

    def test_backfill_groups_old_reports_and_preserves_scope(self):
        profile = self.build()
        self.assertEqual({p["context"] for p in self.points(profile)}, {"Địa phương: Seoul", "Địa phương: Busan"})
        self.assertEqual(set(profile["refs"]), {"old-a", "old-b", "old-product"})
        self.assertEqual(profile["inputs"], 3)
        self.assertEqual(profile["cost_usd"], 0)
        self.assertFalse(profile["stale"])

    def test_new_evidence_updates_one_program_retains_history_and_avoids_repeat_writes(self):
        initial = self.build()
        self.stories.extend([
            self.story("same-a", "2026-09-14", "Seoul", "Đang áp dụng"),
            self.story("change-a", "2026-09-21", "Seoul", "Đã bãi bỏ"),
            self.story("new-c", "2026-09-21", "Jeju", "Thí điểm"),
        ])
        profile = self.build()
        by_context = {p["context"]: p for p in self.points(profile)}
        seoul = by_context["Địa phương: Seoul"]
        self.assertEqual(seoul["status"], "Đã bãi bỏ")
        self.assertEqual(seoul["history"][0]["sources"], ["old-a", "same-a"])
        self.assertEqual(seoul["history"][0]["changed_at"], "2026-09-07")
        self.assertEqual(seoul["last_seen"], "2026-09-21")
        self.assertEqual(by_context["Địa phương: Busan"], next(p for p in self.points(initial) if p["context"].endswith("Busan")))
        self.assertEqual(by_context["Địa phương: Jeju"]["status"], "Thí điểm")
        with mock.patch.object(D, "_save_profile", wraps=D._save_profile) as save:
            self.assertEqual(self.build(), profile)
            save.assert_not_called()

    def test_ambiguous_source_is_queued_and_can_be_added_separately(self):
        self.build()
        ambiguous = self.story("unclear", "2026-10-05", "", "Đề xuất")
        self.stories.append(ambiguous)
        profile = self.build()
        candidate = next(row for row in profile["pending"] if row["sources"] == ["unclear"])
        self.assertEqual(len(self.points(profile)), 2)
        confirmed = self.build({"id": candidate["id"], "action": "add", "section": self.policy,
                                "name": "Chương trình Hỗ trợ Mẹ", "context": "Incheon"})
        self.assertEqual(len(self.points(confirmed)), 3)
        self.assertFalse(confirmed["pending"])
        self.assertEqual(self.build(), confirmed)

    def test_proposal_does_not_replace_an_existing_policy(self):
        initial = self.build()
        self.stories.append(self.story("proposal", "2026-10-05", "Seoul", "Đề xuất"))
        profile = self.build()
        self.assertEqual(self.points(profile), self.points(initial))
        self.assertEqual(profile["pending"][0]["sources"], ["proposal"])

    def test_reviewed_change_keeps_previous_source_and_adds_new_source(self):
        initial = self.build()
        seoul = next(p for p in self.points(initial) if p["context"].endswith("Seoul"))
        self.stories.append(self.story("unclear", "2026-10-05", "", "Đã sửa đổi"))
        candidate = self.build()["pending"][0]
        with self.assertRaisesRegex(ValueError, "mục đã có"):
            self.build({"id": candidate["id"], "action": "update", "target": "unknown"})
        profile = self.build({"id": candidate["id"], "action": "update", "target": seoul["id"],
                              "status": "Đã sửa đổi"})
        changed = next(p for p in self.points(profile) if p["id"] == seoul["id"])
        self.assertEqual(changed["history"][0]["sources"], ["old-a"])
        self.assertEqual(changed["sources"], ["unclear"])
        self.assertEqual(changed["status"], "Đã sửa đổi")
        self.assertFalse(profile["pending"])
        self.assertIn("old-a", profile["refs"])

    def test_duplicate_url_does_not_add_source_or_change_recorded_date(self):
        initial = self.build()
        duplicate = self.story("same-url", "2026-10-05", "Seoul", "Đang áp dụng")
        self.stories.append(dict(duplicate, url=self.stories[0]["url"]))
        updated = self.build()
        self.assertEqual(self.points(updated), self.points(initial))

    def test_existing_profile_items_keep_text_and_sources_during_migration(self):
        prior = {"text": "Hồ sơ ghi nhận chính sách cũ.", "sources": ["old-a"]}
        D._save_profile(self.country, {"sections": [{"name": self.policy, "points": [prior]}]})
        profile = self.build()
        saved = next(p for p in self.points(profile) if p["text"] == prior["text"])
        self.assertEqual(saved["sources"], prior["sources"])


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
    def test_pipeline_money_has_at_most_four_decimals(self):
        from decimal import Decimal
        self.assertEqual(D._pipeline_usd(Decimal("0.033935454")), "0,0339 USD")
        self.assertEqual(D._pipeline_usd(Decimal("0.000030492")), "< 0,0001 USD")
        self.assertEqual(D._pipeline_usd(Decimal("0")), "0 USD")
        self.assertEqual(D._pipeline_usd(None), "Chưa đủ dữ liệu")

    def test_compact_pipeline_omits_historical_guide_and_paid_accounts(self):
        with mock.patch.object(D, "_pipeline_summary") as totals:
            result = D.pipeline(compact=True)
        totals.assert_not_called()
        self.assertEqual(len(result["stages"]), 8)
        self.assertTrue(all(stage["results"] and "compare" not in stage for stage in result["stages"]))
        for stage in result["stages"]:
            self.assertEqual(len(stage["comparison"]), 3 if stage["key"] == "classify" else 2)
            self.assertTrue(all(method and metric and cost for method, _, metric, cost in stage["comparison"]))

    @requires_weekly_reports
    def test_pipeline_summary_uses_snapshot_and_missing_summary_cells(self):
        with mock.patch.object(D, "apify_accounts", return_value={}):
            result = D.pipeline()
        stages = {stage["key"]: dict(stage["card"]["results"]) for stage in result["stages"]}
        effect = result["summary"]["effect"]
        costs = result["summary"]["cost"]["stages"]
        self.assertEqual(set(costs), set(stages))
        self.assertEqual(costs["snapshot"]["value"], "0 USD")
        self.assertEqual(costs["deliver"]["value"], "0 USD")
        self.assertNotIn("Dựng lại báo cáo", [row[0] for row in result["summary"]["speed"]["rows"]])
        self.assertEqual(effect["funnel"][0]["value"], int(stages["snapshot"]["Bài trong bản chốt tuần (mỗi bài một lần)"]))
        hidden = sum(row["summary"] == D.MISSING for row in D.bundle(result["week"], analysis=True)["stories"])
        self.assertEqual(stages["write"]["Tóm tắt không hiển thị"], str(hidden))
        self.assertEqual(D.bottlenecks("pipeline")["items"], [])

    def test_pipeline_stage_cost_distinguishes_missing_and_measured_usage(self):
        costs = D._pipeline_stage_costs({
            "screen": {"usd": 0.123, "missing_usage": 2},
            "write": {"usd": 0, "missing_usage": 1},
            "rank": {"usd": 0, "missing_usage": 0},
        }, D.Decimal("0.928"), "13 tác vụ trong 2 lượt thu")
        self.assertEqual(costs["collect"]["value"], "0,928 USD")
        self.assertEqual(costs["merge"]["value"], "Chưa đo riêng")
        self.assertEqual(costs["screen"]["label"], "Chi phí")
        self.assertEqual(costs["screen"]["value"], "Tạm tính 0,123 USD")
        self.assertEqual(costs["write"]["value"], "Chưa đủ dữ liệu")
        self.assertEqual(costs["rank"]["value"], "0 USD")

    def test_pipeline_archived_costs_match_the_analysis_manifest_only(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "reports" / "weekly-analysis" / "2026-11-23"
            folder.mkdir(parents=True)
            manifest = folder / "manifest.json"
            manifest.write_text('{"in_file": 566}', encoding="utf-8")
            archive = root / "docs" / "benchmarks" / "2026-11-23-analysis-model-cost.json"
            archive.parent.mkdir(parents=True)
            stages = {"merge": {"usd": "0.033935454", "missing_usage": 0, "calls": 800}}
            archive.write_text(json.dumps({"manifest_sha256": D.hashlib.sha256(manifest.read_bytes()).hexdigest(),
                                          "stages": stages, "source": "Langfuse"}), encoding="utf-8")
            meta = {"folder": folder.relative_to(root).as_posix(), "analysis": True}
            with mock.patch.object(D, "ROOT", root):
                self.assertEqual(D._pipeline_model_cost_measurements("2026-11-23", meta), (stages, "Langfuse"))
                self.assertEqual(D._pipeline_model_cost_measurements("2026-11-23", dict(meta, analysis=False))[0], {})
                manifest.write_text('{"in_file": 567}', encoding="utf-8")
                self.assertEqual(D._pipeline_model_cost_measurements("2026-11-23", meta)[0], {})

    def test_pipeline_runtime_excludes_waiting_and_resends(self):
        week = "2026-11-23"

        def measure(key, start, finish, seconds, **other):
            return dict(key=key, started=f"2026-11-30T{start}+07:00", finished=f"2026-11-30T{finish}+07:00",
                        ms=seconds * 1000, exit=0, **other)

        gather = measure("collect", "07:15:00", "07:33:00", 1080)
        snapshot = measure("snapshot", "07:35:00", "07:35:10", 10)
        build = measure("build", "08:00:00", "08:22:00", 1320)
        first = measure("send", "09:30:00", "09:30:20", 20, sent=2)
        resend = measure("send", "11:00:00", "11:01:00", 60, sent=1)

        def run(kind, measurement):
            key = measurement["key"]
            return dict(kind=kind, report_week=week, window=week, targeted=False,
                        started=measurement["started"], finished=measurement["finished"],
                        steps={key: 0}, measurements={key: measurement})

        runs = [run("weekly", gather), run("weekly", snapshot), run("weekly", build),
                run("report", first), run("report", resend)]
        mail = ["2026-11-30T09:30:03+07:00", "2026-11-30T09:30:19+07:00", "2026-11-30T11:00:30+07:00"]
        with mock.patch("delivery.delivery_history", return_value=mail) as history:
            value, source = D._pipeline_elapsed_to_send(week, runs, {})
            self.assertEqual(value, "40 phút 30 giây")
            self.assertIn("2 mail", source)
            history.assert_called_once_with(run_id=f"weekly-{week}")
            self.assertEqual(D._pipeline_elapsed_to_send(week, runs[1:], {})[0], "—")
            self.assertEqual(D._pipeline_elapsed_to_send(week, runs[:3], {})[0], "—")
        with mock.patch("delivery.delivery_history", return_value=[]):
            self.assertEqual(D._pipeline_elapsed_to_send(week, runs, {})[0], "—")

    def test_archived_snapshot_times_are_tied_to_each_artifact(self):
        import hashlib

        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.object(D, "ROOT", root))
        week = "2026-11-23"
        name = "items-2026-11-23_2026-11-29.jsonl"
        archive = root / "docs" / "benchmarks" / (week + "-pipeline-stage-times.json")
        archive.parent.mkdir(parents=True)
        timings = {}
        for kind, start, end in (
            ("weekly", "2026-11-30T07:38:00+07:00", "2026-11-30T07:40:50+07:00"),
            ("weekly-analysis", "2026-12-01T23:31:00+07:00", "2026-12-01T23:32:44+07:00"),
        ):
            path = root / "data" / kind / name
            path.parent.mkdir(parents=True)
            path.touch()
            manifest = json.dumps({"snapshot_at": start}).encode()
            path.with_suffix(".manifest.json").write_bytes(manifest)
            timings[hashlib.sha256(manifest).hexdigest()] = {"finished": end}
        archive.write_text(json.dumps({"snapshot_timings": timings}), encoding="utf8")

        analysis = root / "data" / "weekly-analysis" / name
        self.enterContext(mock.patch.object(D, "run_history", return_value={"runs": []}))
        timing = D._pipeline_timing(week, {"analysis": True}, None, analysis)
        self.assertEqual(timing["stages"]["snapshot"], "Khoảng 1 phút 44 giây")
        analysis.with_suffix(".manifest.json").write_text('{"snapshot_at":"2026-12-01T23:31:01+07:00"}', encoding="utf8")
        timing = D._pipeline_timing(week, {"analysis": True}, None, analysis)
        self.assertEqual(timing["stages"]["snapshot"], "Chưa đo thời lượng")

        profiles = [
            ("collection", "07:15:00", "07:33:00", {"collect": 0}),
            ("build", "07:45:00", "08:07:00", {"report": 0}),
            ("send", "09:30:00", "09:30:30", {"send": 0}),
        ]
        runs = [dict(kind=kind, report_week=week, started=f"2026-11-30T{a}+07:00",
                     finished=f"2026-11-30T{b}+07:00", steps=steps, targeted=False, measurements={})
                for kind, a, b, steps in profiles]
        self.enterContext(mock.patch("delivery.delivery_history", return_value=["2026-11-30T09:30:20+07:00"]))
        value, source = D._pipeline_elapsed_to_send(week, runs, {"snapshot": name})
        self.assertEqual(value, "Khoảng 43 phút 10 giây")
        self.assertIn("Chốt khoảng 2 phút 50 giây của bản đã gửi", source)

    def test_pipeline_apify_cost_keeps_week_windows_and_unknown_charges_separate(self):
        spans = [("2026-11-25T03:28:38+00:00", "2026-11-25T03:50:08+00:00")]
        runs = [
            dict(started="2026-11-25T03:28:38Z", usd=0.475, actor="apify/facebook-search-scraper", status="SUCCEEDED"),
            dict(started="2026-11-25T03:48:01Z", usd=0.6279, actor="apify/instagram-hashtag-scraper", status="SUCCEEDED"),
            dict(started="2026-11-25T03:50:09Z", usd=1, actor="apify/instagram-hashtag-scraper", status="SUCCEEDED"),
            dict(started="2026-11-25T03:45:01Z", usd=10, actor="other/unrelated", status="SUCCEEDED"),
        ]
        keys = D.APIFY_ACCOUNTS
        accounts = {keys[0]: dict(runs=runs), **{key: dict(runs=[]) for key in keys[1:]}}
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

    def test_pipeline_guide_reads_the_slide_heading(self):
        # 08/12/2026: the guide is now slides; /pipeline-guide returned 404 because "#### Pipeline" was gone.
        markdown = ("#### Slide 03 · Khác\n\nKhông lấy\n\n#### Slide 04 · Pipeline xử lý một kỳ\n\n**Lời nói**\n\nTám khâu."
                    "\n\n<details>\n<summary>Chi tiết</summary>\n\nThêm số.\n\n</details>\n\n#### Slide 05 · Golden\n\nKhông lấy")
        rendered = S.pipeline_guide_html(markdown)
        self.assertIn("Tám khâu.", rendered)
        self.assertIn("<h2>Chi tiết</h2>", rendered)
        self.assertIn("Thêm số.", rendered)
        self.assertNotIn("Không lấy", rendered)
        self.assertNotIn("details", rendered)

    @requires_weekly_reports
    def test_every_stage_has_method_steps_results_and_sourced_comparisons(self):
        data = D.pipeline()
        self.assertTrue(data["summary"]["effect"]["funnel"])
        stages = data["stages"]
        self.assertEqual(len(stages), 8)
        for st in stages:
            card = st["card"]
            self.assertTrue(card["method"] and card["input"] and card["output"] and card["results"])
            self.assertEqual(len(card["comparison"]), 3 if st["key"] == "classify" else 2)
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


def test_dashboard_article_page_filters_before_pagination():
    def row(i):
        return dict(title=f'Bài {i}', url=f'https://example.com/{i}', published='2026-11-24', seen=None,
                    relevance='high', language='vi', country='Việt Nam', groups=['Web'], report=bool(i % 2),
                    scopes=['Ở cữ'], scope_kind='Chỉ ở cữ')
    rows = [row(i) for i in range(90)]
    with mock.patch.object(D, 'articles', return_value={'rows': rows, 'total': 90}):
        result = D.article_page({'page': '2', 'week': '2026-11-23', 'in_report': '1', 'scope': 'Ở cữ'})
    assert result['matched'] == 45
    assert result['page'] == result['pages'] == 2
    assert result['rows'] == rows[81::2]
    assert result['country_counts'] == {'Việt Nam': 90}


def test_dashboard_article_weeks_ignore_future_issue_dates():
    base = dict(title='Bài', url='https://example.com/a', relevance='high', language='en', country='Hoa Kỳ',
                groups=['Nghiên cứu'], report=False, scopes=[], scope_kind='')
    rows = [dict(base, published='2027-01-01', seen='2026-11-25'), dict(base, published='2026-11-24', seen='2026-11-25')]
    with mock.patch.object(D, 'articles', return_value={'rows': rows, 'total': 2}):
        result = D.article_page({'week': '2026-11-23'})
    assert result['weeks'] == ['2026-11-23']
    assert result['matched'] == 2


def test_dashboard_report_list_paginates_across_weeks_and_retrieves_detail():
    def bundle(week, *, analysis=False):
        return {'meta': {'monday': week}, 'compare': {}, 'stories': [
            dict(id=f'{week}-{i}', title=str(i), dimension='Dịch vụ mới', groups=['Web'],
                 country='Việt Nam', country_code='VN', evidence={'source': 'detail'}) for i in range(30)
        ]}
    first, second = '2026-11-16', '2026-11-23'
    with mock.patch.object(D, 'bundle', side_effect=bundle):
        page = S.report_list({'weeks': f'{first},{second}', 'page': '2', 'country': 'Việt Nam'})
        detail = S.report_story({'week': first, 'id': f'{first}-25'})
    assert page['total'] == page['matched'] == 60
    assert len(page['rows']) == 25 and page['rows'][5]['week'] == second
    assert 'evidence' not in page['rows'][0]
    assert detail['evidence'] == {'source': 'detail'}


def test_analysis_folder_accepts_an_archived_report_week(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "REPORTS", tmp_path)
    week = "2026-10-26"
    archive = tmp_path / "backcut-v3" / week
    replay = tmp_path / "weekly-analysis" / week
    for folder in (archive, replay):
        folder.mkdir(parents=True)
        for name in ("manifest.json", "decisions.json", "BC53.xlsx"):
            (folder / name).touch()
    assert D.week_folder(week) == (archive, "rebuilt")
    assert D.analysis_week_folder(week) == replay


def test_weekly_analysis_updates_overview_and_report_but_keeps_published_email(tmp_path, monkeypatch):
    from openpyxl import Workbook
    import chatbot
    import subscriptions
    from test_chatbot import fake_embed

    reports = tmp_path / "reports"
    week = "2026-11-23"
    monkeypatch.setattr(D, "ROOT", tmp_path)
    monkeypatch.setattr(D, "REPORTS", reports)
    monkeypatch.setattr(D, "_overview_backfill", lambda: {})
    monkeypatch.setattr(D, "_overview_sent_mail", lambda *_: (None, None))
    (tmp_path / "sources.json").write_text("{}", encoding="utf-8")

    def fixture(base, ids, scope, collected):
        folder = reports / base / week
        folder.mkdir(parents=True)
        manifest = dict(in_file=len(ids), stories=len(ids), overview={"groups": {"Search engine": {"thu được": collected}}})
        (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        (folder / "decisions.json").write_text(json.dumps([dict(item_id=id, route="keep", country="VN") for id in ids]),
                                               encoding="utf-8")
        book = Workbook()
        book.active.append(["Mã tin", "Tiêu đề", "Phạm vi", "Điểm xếp hạng", "Link gốc"])
        for rank, id in enumerate(ids):
            book.active.append([id, id, scope, 3 - rank / 10, "https://example.invalid/" + id])
        book.save(folder / "BC53.xlsx")
        book.close()
        return folder

    published = fixture("weekly", ["published"], "Ở cữ", 9)
    email = EmailMessage()
    email["Subject"] = "Published report"
    email.set_content("Published message.")
    (published / "BC53.eml").write_bytes(email.as_bytes())
    monkeypatch.setattr(chatbot, "CHAT_DIR", tmp_path / "chat")
    index = tmp_path / "kite.sqlite3"
    assert chatbot.build_index(path=index, embed=fake_embed)["stories"] == 1
    analysis = fixture("weekly-analysis", [f"replay-{i}" for i in range(6)], "Chăm sóc sau sinh", 8)
    assert subscriptions.preview({"week": week})["matched"] == 6
    assert chatbot.week_records([week]) == 8
    monkeypatch.setattr(chatbot, "embed_texts", fake_embed)
    chatbot.ensure_index(path=index, wait=False)
    with closing(chatbot._connect(index)) as db:
        assert chatbot.load_story(db, "published") is None
        assert chatbot.load_story(db, "replay-0")["analysis"]
    assert not chatbot.build_index(path=index, embed=fake_embed)["changed"]
    expected_top = [f"replay-{i}" for i in range(5)]

    overview = D.overview("latest")
    assert [s["id"] for s in overview["top"]] == expected_top
    assert overview["kpis"][0]["value"] == 6
    assert overview["trend"][-1]["in_file"] == 6
    assert D.trends(week)["stories"] == 6
    countries = D.country_trends()
    assert countries["detail"]["total"] == 6
    assert [s["id"] for s in countries["detail"]["recent"][:2]] == ["replay-0", "replay-1"]  # highest score first
    assert countries["countries"][0]["share"] == 100.0
    report = S.report_list({"weeks": week})
    assert report["total"] == 6
    assert report["weeks"][0]["collected"] == 8
    assert report["weeks"][0]["released_collected"] == 9
    assert overview["released_collected"] == 9
    assert S.report_story({"week": week, "id": "replay-0", "analysis": "1"})["title"] == "replay-0"
    assert S.report_story({"week": week, "id": "published"})["title"] == "published"
    assert D.week_folder(week)[0] == published
    assert D.analysis_week_folder(week) == analysis
    assert report["weeks"][0]["has_eml"] is False
    replay_email = EmailMessage()
    replay_email["Subject"] = "Analysis report"
    replay_email.set_content("6 stories.")
    replay_email.add_attachment((analysis / "BC53.xlsx").read_bytes(), maintype="application",
                                subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="BC53.xlsx")
    (analysis / "BC53.eml").write_bytes(replay_email.as_bytes())
    report_email = S.report_list({"weeks": week, "tab": "email"})
    assert report_email["weeks"][0]["has_eml"] is True
    assert report_email["scope_counts"] == {"Chỉ chăm sóc sau sinh": 6}
    assert D.email_preview(week, analysis=True)["subject"] == "Analysis report"

    handler = object.__new__(S.Dashboard)
    handler.is_local_host = lambda: True
    handler.guard = lambda *_: {"role": "staff"}
    handler.respond = mock.Mock()
    for name in ("BC53.xlsx", "BC53.eml"):
        handler.path = f"/download?week={week}&file={name}&analysis=1"
        handler.do_GET()
        payload, _, filename = handler.respond.call_args.args
        assert payload == (analysis / name).read_bytes()
        assert "-phan-tich" in filename
    handler.path = f"/download?week={week}&file=BC53.eml"
    handler.do_GET()
    assert handler.respond.call_args.args[0] == (published / "BC53.eml").read_bytes()
    assert D.email_preview(week)["subject"] == "Published report"
    monkeypatch.setattr(D, "collection_profile", lambda **_: None)
    monkeypatch.setattr(D, "recipients_view", lambda: {"recipients": []})
    monkeypatch.setattr(D, "_schedule_items", lambda: [])
    monkeypatch.setattr(D, "_delivery_items", lambda: [])
    monkeypatch.setattr("report_operations.delivery_states", lambda _: {"fixture": "sent"})
    pipeline = D.pipeline(week, compact=True)
    assert pipeline["analysis"]
    delivery = dict(pipeline["stages"][-1]["results"])
    assert delivery["Tin trong Excel"] == "6"
    assert delivery["Người nhận bản đã phát hành"] == "1"


def test_dashboard_versioned_assets_change_with_content(tmp_path):
    import dashboard_server as S

    assets = tmp_path / "dashboard"
    assets.mkdir()
    html = b'<link href="/style.css"><script src="/app.js"></script><script src="/charts.js"></script>'
    (assets / "index.html").write_bytes(html)
    for file in ("style.css", "app.js", "charts.js"):
        (assets / file).write_bytes(b"first")
    with mock.patch.object(S, "ROOT", tmp_path):
        first, policy = S.asset_response("/", {})
        assert policy == "no-store"
        import re
        version = re.search(rb"/app.js\?v=([0-9a-f]+)", first).group(1).decode()
        assert S.asset_response("/app.js", {"v": version}) == (b"first", "public, max-age=31536000, immutable")
        assert S.asset_response("/app.js", {}) == (b"first", "no-store")
        (assets / "app.js").write_bytes(b"second")
        assert S.asset_response("/app.js", {"v": version}) == (b"second", "no-store")
        assert S.asset_response("/", {})[0] != first


def test_dashboard_trends_include_findings_for_resolved_week():
    import dashboard_server as S

    with mock.patch.object(S.data, "trends", return_value={"week": "2026-11-23"}) as trends:
        with mock.patch.object(S.data, "overview", return_value={"findings": [{"text": "A"}], "unused": []}) as overview:
            assert S.trends_page(None) == {"week": "2026-11-23", "findings": [{"text": "A"}]}
    trends.assert_called_once_with(None)
    overview.assert_called_once_with("week:2026-11-23")


def test_trends_page_compares_rise_with_the_same_base_as_the_table():
    import dashboard_server as S

    trend = {"week": "2026-11-23", "stories": 566, "base_stories": 1422, "base_weeks": ["a", "b", "c", "d"],
             "rising_countries": [{"name": "Hàn Quốc", "delta": 11.0, "count": 119, "base_count": 142}]}
    findings = [{"text": "Hàn Quốc có nhiều tin nhất."}, {"text": "Tỷ trọng tăng nhiều nhất so với kỳ trước: Hàn Quốc"}, {"text": "Khác"}]
    with mock.patch.object(S.data, "trends", return_value=trend):
        with mock.patch.object(S.data, "overview", return_value={"findings": findings}):
            texts = [f["text"] for f in S.trends_page(None)["findings"]]
    assert texts[0] == "Hàn Quốc có nhiều tin nhất." and texts[2] == "Khác"
    assert texts[1] == ("Tỷ trọng tăng nhiều nhất so với 4 tuần có dữ liệu trước đó: Hàn Quốc, từ 10% (142/1422 tin) "
                        "lên 21% (119/566 tin).")


def test_dashboard_json_gzip_negotiation():
    import gzip
    handler = object.__new__(S.Dashboard)
    handler.respond = mock.Mock()
    value = {'text': 'ở cữ' * 500}
    handler.headers = {'Accept-Encoding': 'gzip;q=0, *;q=1'}
    handler.send_json(value)
    assert json.loads(handler.respond.call_args.args[0]) == value
    handler.headers = {'Accept-Encoding': 'br, gzip;q=0.5'}
    handler.send_json(value)
    assert json.loads(gzip.decompress(handler.respond.call_args.args[0])) == value
    assert ('Content-Encoding', 'gzip') in handler.respond.call_args.kwargs['headers']


def test_windows_disabled_task_has_no_next_run(monkeypatch):
    import json as _json
    import subprocess as _subprocess
    tasks = [dict(name="BC53 weekly cut-off", state="Disabled", next="2026-12-07T06:00:00.0000000+07:00", last=None,
                  result=0x800710E0, action="-File run_weekly.ps1", triggers="MSFT_TaskWeeklyTrigger|2026-11-30T06:00:00|2"),
             dict(name="BC53 weekly report", state="Ready", next="2026-12-07T09:30:00.0000000+07:00", last=None,
                  result=267011, action="-File run_report.ps1", triggers="MSFT_TaskWeeklyTrigger|2026-11-30T09:30:00|2")]
    monkeypatch.setattr(D.os, "name", "nt")
    monkeypatch.setattr(D, "_memo_stale", lambda key, stamp, build: build())
    monkeypatch.setattr(D.subprocess, "run", lambda *a, **k: _subprocess.CompletedProcess(a, 0, _json.dumps(tasks)))
    by_name = {t["name"]: t for t in D.schedules()["tasks"]}
    assert by_name["BC53 weekly cut-off"]["next"] is None
    assert by_name["BC53 weekly cut-off"]["result_vi"] == "Windows từ chối chạy tác vụ"
    assert by_name["BC53 weekly report"]["next"].startswith("2026-12-07T09:30")


def test_windows_once_task_note_names_its_step(monkeypatch):
    import json as _json
    import subprocess as _subprocess
    tasks = [dict(name="BC53 weekly cut-off once 2026-11-30", state="Ready", next=None, last=None, result=0,
                  action="-File run_weekly.ps1", triggers="MSFT_TaskTimeTrigger|2026-11-30T07:00:00|0"),
             dict(name="BC53 report once 2026-11-20", state="Ready", next=None, last=None, result=0,
                  action="-File run_report.ps1 -WeekStart 2026-11-09", triggers="MSFT_TaskTimeTrigger|2026-11-20T10:00:00|0")]
    monkeypatch.setattr(D.os, "name", "nt")
    monkeypatch.setattr(D, "_memo_stale", lambda key, stamp, build: build())
    monkeypatch.setattr(D.subprocess, "run", lambda *a, **k: _subprocess.CompletedProcess(a, 0, _json.dumps(tasks)))
    notes = {t["name"]: t["note"] for t in D.schedules()["tasks"]}
    assert notes["BC53 weekly cut-off once 2026-11-30"] == "Thu thập và chốt dữ liệu một lần"
    assert notes["BC53 report once 2026-11-20"] == "Gửi báo cáo một lần"


def test_service_price_helpers_keep_ranges_and_skip_non_service_amounts():
    row = {"amounts": ["15.000 nhân dân tệ"], "text": "Gói 28 ngày giá 3.600–15.000 nhân dân tệ."}
    assert D._with_ranges(row)["amounts"] == ["3.600–15.000 nhân dân tệ"]
    row = {"amounts": ["US$2,250", "US$4,500"], "text": "Giá từ US$2,250 tới 2,250–US$4,500 mỗi tháng."}
    assert D._with_ranges(row)["amounts"] == ["2,250–US$4,500"]
    assert D.NOT_SERVICE_PRICE.search("Bảo hiểm chi trả 80% chi phí")
    assert D.NOT_SERVICE_PRICE.search("Học phí khóa đào tạo bảo mẫu")
    assert not D.NOT_SERVICE_PRICE.search("Gói hai tuần ở trung tâm giá 2,16 triệu won")
    assert D._currency("1,5 triệu won") == "won" and D._currency("NT$120.000") == "Đài tệ" and D._currency("12.000 tệ") == "nhân dân tệ"


@requires_weekly_reports
def test_dimension_finding_says_majority_only_above_half():
    # UX review 08/12/2026: 40% is the largest dimension, not "phần lớn".
    o = D.overview("latest")
    text = next(f["text"] for f in o["findings"] if f["text"].startswith("Chiều thông tin"))
    top = max(o["dimensions"], key=lambda x: x["value"])
    majority = 2 * top["value"] > sum(x["value"] for x in o["dimensions"])
    assert ("phần lớn" in text) == majority


@requires_weekly_reports
def test_bell_follows_the_week_on_screen_and_skips_planned_drops():
    # 08/12/2026: the bell answered for the latest week whatever week the Report page showed, and flagged red the
    # Newsletter rows dropped on purpose at collection time ("lạc chủ đề lúc thu").
    weeks = [w["monday"] for w in D.periods()["weeks"]]
    old = weeks[1] if len(weeks) > 1 else weeks[0]
    assert D.bottlenecks("report", old)["week"] == old
    assert D.bottlenecks("report", "1999-01-04")["week"] == D.periods()["latest"]
    for item in D.bottlenecks("report", old)["items"]:
        assert D.PLANNED_DROP not in item["why"] and "Chưa rõ nhóm" not in item["where"]
        if item["link"] and "period" in item["link"]["params"]:
            assert item["link"]["params"]["period"] == f"week:{old}"


def test_bell_pages_without_checks_say_so():
    for page in D.NO_CHECKS:
        assert D.bottlenecks(page)["checks"] is False
    assert D.bottlenecks("accounts")["checks"] is True


def test_bell_fix_advice_uses_dashboard_page_names():
    text = " ".join(fix for _, fix in D.FIXES)
    for old in ("Task Scheduler", "Manual runs", "Accounts", "Knowledge", "weekly-*.log", "23/11"):
        assert old not in text
    assert D._fix_for("Kiểm tra") and D._fix_for("Theo dõi")
