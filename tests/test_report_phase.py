"""Report phase (18/11/2026): model-input policy, redaction, Jev battery routing, numbers, stories, weekly report."""
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

import screen
import weekly_report as W
from baseline import evidence_for, redact_personal
from collect import model_input_allowed


def answers(scope=0.9, exclude=0.05, dims=(0.9, 0.1, 0.1, 0.1), usefulness=2.0, flags=0.05):
    a = dict(scope_confinement=scope, scope_postpartum=scope, news_event=0.8)
    a.update({name: exclude for name in screen.EXCLUDE})
    a.update(dict(zip(screen.DIMENSIONS, dims)))
    a.update({name: flags for name in screen.FLAGS})
    a["usefulness"] = dict(score=usefulness, norm=usefulness / 3, confidence=0.9, p={})
    a["specificity"] = dict(score=1.0, norm=1 / 3, confidence=0.9, p={})
    return a


class FakeJev:
    model = "fake-jev"

    def __init__(self, scope=0.9, estimated_usd=0.0):
        self.calls, self.scope = [], scope
        self.estimated_usd = estimated_usd

    def call(self, stage, state, questions):
        self.calls.append(dict(stage=stage, estimated_usd=self.estimated_usd))
        out = {}
        for name, q in questions.items():
            if q["type"] == "noul":
                value = self.scope if name.startswith("scope") else 0.9 if name == "dim_services" else 0.05
                out[name] = {"type": "noul", "noul": value}
            else:
                out[name] = {"type": "score", "score": 2.0, "confidence": 0.9, "probabilities": {"2": 1.0}}
        return out


class FakeLuna:
    def __init__(self, estimated_usd=0.0):
        self.calls = []
        self.estimated_usd = estimated_usd

    def ask(self, stage, prompt, data, schema):
        self.calls.append(dict(stage=stage, estimated_usd=self.estimated_usd))
        if stage == "classify":
            return dict(scopes=["postpartum_care"], dimension="services", reason="ok", disposition="keep")
        if stage == "draft":
            if "source_sentences" in data:
                evidence = dict(evidence_id=data["source_sentences"][0]["id"] if data["source_sentences"] else "")
            else:
                first = data["evidence"].split()[:4]
                evidence = dict(evidence_quote="“" + " ".join(first) + "”")
            return dict(title_vi="Tiêu đề", summary_vi="Tóm tắt 179 triệu", specifications="", feedback="", **evidence)
        return dict(supported=True, reason="")


class PolicyAndRedaction(unittest.TestCase):
    def test_model_input_follows_access_and_explicit_policy(self):
        self.assertTrue(model_input_allowed({}, {"A": {"access": "metadata_allowed"}}))
        self.assertTrue(model_input_allowed({}, {"A": {"access": "public_unreviewed"}}))
        self.assertTrue(model_input_allowed({}, {"A": {"access": "unofficial_tool"}}))  # no DPO gate (19/11/2026)
        self.assertFalse(model_input_allowed({}, {"A": {"access": "pending"}}))
        self.assertFalse(model_input_allowed({}, {"A": {"access": "metadata_allowed", "model_input": False}}))
        self.assertFalse(model_input_allowed({"open_access": False}, {"A": {"access": "metadata_allowed",
                                                                         "model_input": "open_access"}}))

    def test_model_input_since_skips_records_gathered_before_opening(self):
        route = {"A": {"access": "pending", "model_input": True, "model_input_since": "2026-11-18T08:00:00+00:00"}}
        self.assertFalse(model_input_allowed({"first_seen_at": "2026-11-17T01:00:00+00:00"}, route))
        self.assertTrue(model_input_allowed({"first_seen_at": "2026-11-19T01:00:00+00:00"}, route))

    def test_redaction_keeps_prices(self):
        text = redact_personal("@mai.anh gọi 0912 345 678, mail a.b@x.vn, https://x.com/a — gói 20.000.000 đ")
        self.assertNotIn("0912", text)
        self.assertNotIn("mai.anh", text)
        self.assertNotIn("a.b@x.vn", text)
        self.assertIn("20.000.000", text)

    def test_social_placeholder_title_is_not_sent(self):
        row = dict(kind="post", group=["social_community"], title="Bluesky public post",
                   evidence_excerpt="Mãe de 11 dias, exausta", model_input_allowed=True)
        text, level = evidence_for(row)
        self.assertEqual(level, "excerpt")
        self.assertNotIn("Bluesky public post", text)


class Routing(unittest.TestCase):
    def route(self, tier, a, **extra):
        return screen.route(dict(relevance_hint=tier, **extra), dict(evidence="excerpt", answers=a, error=None))[0]

    def test_tiers(self):
        self.assertEqual(self.route("high", answers(scope=0.5)), "keep")
        self.assertEqual(self.route("high", answers(scope=0.9, exclude=0.9)), "drop")
        self.assertEqual(self.route("medium", answers(scope=0.9)), "keep")
        self.assertEqual(self.route("medium", answers(scope=0.5)), "luna")
        self.assertEqual(self.route("medium", answers(scope=0.1)), "drop")
        self.assertEqual(self.route("low", answers(scope=0.8)), "drop")
        self.assertEqual(self.route("low", answers(scope=0.9)), "keep")
        self.assertEqual(self.route("low", answers(scope=0.5), parent_relevance_hint="high"), "luna")

    def test_no_evidence_and_dimension(self):
        self.assertEqual(screen.route({"relevance_hint": "high"}, dict(evidence="none", answers=None, error=None))[0],
                         "no_evidence")
        self.assertEqual(screen.dimension(answers()), "services")
        self.assertIsNone(screen.dimension(answers(dims=(0.2, 0.3, 0.1, 0.4))))

    def test_parse_rejects_wrong_types(self):
        with self.assertRaises(Exception):
            screen.parse({"scope_confinement": {"type": "score"}}, {"scope_confinement": screen.SCOPE["scope_confinement"]})


class NumbersAndStories(unittest.TestCase):
    def test_values_handle_formats_that_triggered_false_flags(self):
        for written, source in [
            ("7 triệu chứng", "7 síntomas"),
            ("1.000 ngày", "1 000 premiers jours"),
            ("100.000 ca sinh", "100 000 naissances"),
            ("1.454 m²", "1천454㎡"),
            ("khoảng 50 triệu won", "5천만원대"),
            ("khoảng 50 triệu won", "5000여 만원"),
            ("40 ngày", "forty-day recovery period"),
            ("16 bang", "sixteen states"),
            ("60%", "Sixty percent of facilities"),
        ]:
            with self.subTest(written=written, source=source):
                self.assertEqual(W.unsupported_values(written, source), [])
        self.assertEqual(W.values("theo 20minutos.es và https://24horas.pt/tin/400"), set())
        self.assertEqual(W.values("7 triệu chứng"), {7})
        self.assertEqual(W.unsupported_values("6 tỷ won", "6억원"), ["6000000000"])  # 01/12/2026: no "6e+09"
        self.assertEqual(W.unsupported_values("1.454 m²", "1천350㎡"), ["1454"])

    def test_values_understand_units(self):
        self.assertEqual(W.unsupported_values("1,79 triệu won", "179만원"), [])
        self.assertEqual(W.unsupported_values("43.000 chữ ký", "43mila firme"), [])
        self.assertEqual(W.unsupported_values("500.000 yên", "50万円"), [])
        self.assertEqual(W.unsupported_values("giá 250.000 đồng", "giá 200.000 đồng"), ["250000"])
        self.assertEqual(W.unsupported_values("hai khu vực, 2 khu", "two areas"), [])

    def test_reposts_are_one_source(self):
        a = dict(url="https://a.com/x", title="Postpartum hotels with midwives are catching on in Japan")
        b = dict(url="https://b.com/y", title="Postpartum hotels with midwives are catching on in Japan")
        c = dict(url="https://c.com/z", title="Japan: midwife-staffed hotels draw new mothers after birth")
        self.assertEqual(W.independent_sources([a, b]), 1)
        self.assertEqual(W.independent_sources([a, b, c]), 2)

    def test_seeding_and_blocklist(self):
        text = "Trung tâm ở cữ ABC dịch vụ tuyệt vời, mẹ nào cần thì inbox em nhé, giá tốt lắm luôn"
        posts = [dict(url=f"https://bsky.app/p/{i}", kind="post", group=["social_community"], evidence_excerpt=text)
                 for i in range(3)]
        self.assertEqual(len(W.seeding(posts)), 3)
        self.assertEqual(W.seeding(posts[:2]), set())
        self.assertTrue(W.blocked("https://news.bad.example/a", {"bad.example"}))
        self.assertFalse(W.blocked("https://good.example/a", {"bad.example"}))


class Country(unittest.TestCase):
    def story(self, **lead):
        lead = dict(dict(url="https://x.example/a", kind="post", language="en"), **lead)
        return dict(lead=lead, members=[lead])

    def test_order_rules_text_author_language(self):
        no_author = lambda record: None  # noqa: E731
        self.assertEqual(W.story_country(self.story(country="FR", country_basis="text_title"), no_author),
                         ("FR", "text_title"))
        s = dict(self.story(language="ja"), text_country=dict(code="KR", evidence="서울"))
        self.assertEqual(W.story_country(s, no_author), ("KR", "text_model"))
        research = self.story(kind="research", url="https://doi.org/10.1/abc", language="ja")
        self.assertEqual(W.story_country(research, lambda record: "CN"), ("CN", "author"))
        self.assertEqual(W.story_country(self.story(language="ja"), no_author), ("JP", "language"))
        self.assertEqual(W.country_hints(self.story(language="ja")), [{"code": "JP", "basis": "language"}])
        self.assertEqual(W.story_country(self.story(language="en"), no_author), (None, "unknown"))
        self.assertEqual(W.story_country(self.story(language="es"), no_author), (None, "unknown"))

    def test_draft_country_needs_a_real_quote(self):
        pool = {"https://example.com/research": "Tianjin Health and Medical Data Platform (2014–2023) cohort"}
        self.assertEqual(W.grounded_country(dict(country="cn", country_evidence="“Tianjin Health”"), pool)["code"], "CN")
        self.assertIsNone(W.grounded_country(dict(country="CN", country_evidence="Beijing"), pool))
        self.assertIsNone(W.grounded_country(dict(country="XX", country_evidence="Tianjin"), pool))

    def test_cell_names_the_basis(self):
        self.assertEqual(W.country_cell("JP", "language"), "Nhật Bản (suy theo ngôn ngữ)")
        self.assertEqual(W.country_cell("JP", "text_title"), "Nhật Bản")
        self.assertEqual(W.country_cell(None, "unknown"), W.MISSING)

    def test_openalex_first_author_then_majority(self):
        from countries import openalex_authors
        work = {"authorships": [{"countries": []}, {"countries": ["US"]}, {"countries": ["US", "GB"]}]}
        self.assertEqual(openalex_authors("10.1/x", lambda url: work), "US")
        tie = {"authorships": [{"countries": []}, {"countries": ["US"]}, {"countries": ["GB"]}]}
        self.assertIsNone(openalex_authors("10.1/x", lambda url: tie))
        first = {"authorships": [{"countries": ["TH"]}, {"countries": ["US"]}]}
        self.assertEqual(openalex_authors("10.1/x", lambda url: first), "TH")


class WeeklyReport(unittest.TestCase):
    def snapshot(self, folder, records):
        monday = date(2026, 11, 9)
        path, manifest, _ = W.snapshot_paths(monday, folder)
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
        manifest.write_text(json.dumps(dict(window_from="2026-11-09T00:00:00+07:00",
                                            window_until="2026-11-16T00:00:00+07:00",
                                            snapshot_at="2026-11-16T02:00:00+00:00")), encoding="utf-8")
        return monday

    @staticmethod
    def body(folder):
        from email import policy
        from email.parser import BytesParser
        message = BytesParser(policy=policy.default).parsebytes((folder / "BC53.eml").read_bytes())
        return message.get_body(("plain",)).get_content()

    def record(self, i, **extra):
        return dict(dict(url=f"https://news{i}.example/a", title=f"Trung tâm ở cữ mở gói mới số {i} tại Hà Nội",
                         kind="article", group=["search"], relevance_hint="high", model_input_allowed=True,
                         evidence_excerpt=f"Gói 28 đêm giá 179 triệu đồng, mở tại Hà Nội, tin {i}",
                         published_at="2026-11-10", story_id=f"s{i}", language="vi", country="VN",
                         window_basis="published"), **extra)

    def test_build_writes_two_sheets_and_flags(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            records = [self.record(1), self.record(2, published_at=None, window_basis="first_seen",
                                                  first_seen_at="2026-11-12T01:00:00+00:00"),
                       self.record(3, url="https://blocked.example/x"),
                       dict(self.record(4), kind="post", group=["social_community"], model_input_allowed=False)]
            monday = self.snapshot(tmp, records)
            folder, manifest = W.build(monday, jev=FakeJev(estimated_usd=0.001), luna=FakeLuna(estimated_usd=None),
                                       out_dir=tmp / "out", snapshot_dir=tmp,
                                       blocklist={"blocked.example"}, history=set(), cache=screen.Cache(tmp / "c.jsonl"),
                                       gated={}, author_country=lambda record: None)
            self.assertEqual(set(manifest["stage_ms"]), {"merge", "screen", "write", "classify", "rank", "export"})
            self.assertTrue(all(ms >= 0 for ms in manifest["stage_ms"].values()))
            costs = manifest["stage_model_costs"]
            self.assertEqual(set(costs), set(manifest["stage_ms"]))
            self.assertGreater(costs["screen"]["usd"], 0)
            self.assertGreater(costs["write"]["missing_usage"], 0)
            self.assertEqual(costs["classify"], {"usd": 0, "missing_usage": 0})
            self.assertAlmostEqual(sum(row["usd"] for row in costs.values()), manifest["cost_usd"]["jev"])
            self.assertEqual(json.loads((folder / "manifest.json").read_bytes())["stage_model_costs"], costs)
            book = load_workbook(folder / "BC53.xlsx")
            self.assertEqual(book.sheetnames, ["Danh sách tin", "Tổng hợp kỳ"])
            sheet = book["Danh sách tin"]
            rows = list(sheet.iter_rows(values_only=True))
            col = {name: i for i, name in enumerate(rows[0])}
            self.assertEqual(len(rows) - 1, 2)
            undated = next(r for r in rows[1:] if r[col["Ngày đăng"]] == W.MISSING)
            self.assertIn("Chưa có ngày đăng", undated[col["Cần kiểm tra"]])
            # 26/11/2026: STT first, an Excel table (filters), real dates, one value per filterable column
            self.assertEqual(rows[0][0], "STT")
            self.assertEqual([r[0] for r in rows[1:]], [1, 2])
            self.assertEqual(list(sheet.tables), ["DanhSachTin"])
            self.assertEqual(sheet.freeze_panes, "C2")
            active = [(s.pane, s.activeCell) for s in sheet.sheet_view.selection]
            self.assertEqual(active, [("topRight", "C1"), ("bottomLeft", "A2"), ("bottomRight", "C2")])  # not A1
            hidden = {f.colId for f in sheet.tables["DanhSachTin"].autoFilter.filterColumn if f.hiddenButton}
            shown = {rows[0][i] for i in range(len(rows[0])) if i not in hidden}
            self.assertEqual(shown, {"Chiều thông tin", "Phạm vi", "Quốc gia", "Ngôn ngữ gốc", "Luồng thu thập"})
            dated = next(r for r in rows[1:] if r is not undated)
            self.assertIsInstance(dated[col["Ngày đăng"]], datetime)
            for name in ("Chiều thông tin", "Phạm vi", "Quốc gia", "Luồng thu thập"):
                self.assertTrue(all("," not in str(r[col[name]]) and "(" not in str(r[col[name]]) for r in rows[1:]), name)
            summary = [r[0] for r in book["Tổng hợp kỳ"].iter_rows(values_only=True) if r[0]]
            for title in ("2. Số tin theo chiều thông tin", "4. Số bài theo luồng thu thập", "6. Số tin theo quốc gia"):
                self.assertIn(title, summary)
            self.assertEqual(set(manifest["rankings"]), {"R0", "R1", "R2", "R3", "SJ", "J3B", "R2F", "SJF", "J3BF"})  # v3 (25/11)
            groups = manifest["overview"]["groups"]
            self.assertEqual(groups["Search engine"]["loại · blocked"], 1)
            self.assertEqual(groups["Mạng xã hội & cộng đồng"]["chưa xử lý được"], 1)
            self.assertIn("2 tin điểm cao nhất", self.body(folder))
            self.assertIn("Kính gửi Anh/Chị", self.body(folder))

    def test_weekly_source_links_round_trip_with_banded_rows(self):
        from openpyxl import Workbook
        from dashboard_data import _report_excel_rows

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "BC53.xlsx"
            book = Workbook()
            sheet = book.active
            sources = "https://example.org/one\nhttps://example.org/two"
            W.write_list_sheet(sheet, [
                dict(title="Tin có hai nguồn", url="https://example.org/main", links=sources),
                dict(title="Tin có một nguồn", url="https://example.net/main", links="https://example.net/one"),
            ], "09/11–15/11/2026")
            self.assertEqual(sheet["H2"].value, "Mở link")
            self.assertEqual(sheet["I2"].value, "Mở link 2\nLink 3 ở cuối bảng")
            self.assertEqual(sheet["I2"].hyperlink.target, "https://example.org/one")
            self.assertFalse(sheet["I2"].hyperlink.location)
            self.assertEqual(sheet["A5"].value, "1. Tin có hai nguồn")
            self.assertEqual([(sheet[f"B{r}"].value, sheet[f"B{r}"].hyperlink.target) for r in (6, 7)],
                             [("Mở link 2", "https://example.org/one"), ("Mở link 3", "https://example.org/two")])
            self.assertFalse([c for row in sheet.iter_rows() for c in row if c.hyperlink and c.hyperlink.location])
            self.assertEqual(sheet["I3"].value, "Mở link 2")
            self.assertEqual(sheet["A2"].fill.fgColor.rgb[-6:], "FFFFFF")
            self.assertEqual(sheet["A3"].fill.fgColor.rgb[-6:], W.BAND)
            book.save(path)
            heading, first, second = _report_excel_rows(path)
            self.assertEqual(first[heading.index("Link gốc")], "https://example.org/main")
            self.assertEqual(first[heading.index("Link cùng nội dung")], sources)
            self.assertEqual(second[heading.index("Link cùng nội dung")], "https://example.net/one")

    def test_email_has_html_table_and_escapes(self):
        rows = [dict(title=f"Tin <b>{i}</b> & co", summary="Tóm tắt", url=f"https://news{i}.example/a",
                     country="Hàn Quốc", dimension="Dịch vụ mới", scopes="Ở cữ", published="2026-11-12", independent=2,
                     check="Chưa có ngày đăng" if i == 1 else "") for i in range(1, 8)]
        rows[4]["scopes"] = "Chăm sóc sau sinh"
        rows[5]["scopes"] = W.BOTH_SCOPES
        rows[6]["scopes"] = W.MISSING
        message = W.compose_email(date(2026, 11, 9), rows, dict(countries={"Hàn Quốc": 7}, dimensions={"Dịch vụ mới": 7}),
                                  b"xlsx")
        self.assertTrue(str(message["Subject"]).startswith("[MediReport] Báo cáo tuần"))
        from email import policy
        from email.parser import BytesParser

        period = W.Span(date(2026, 11, 29), date(2026, 11, 30))
        custom = W.compose_email(period, rows, dict(countries={}, dimensions={}), b"xlsx")
        subject = BytesParser(policy=policy.default).parsebytes(custom.as_bytes())["Subject"]
        self.assertEqual(str(subject),
                         "[MediReport] Báo cáo kỳ: Xu hướng thị trường ở cữ và chăm sóc sau sinh | Kỳ 29/11–30/11/2026")
        html = message.get_body(("html",)).get_content()
        plain = message.get_body(("plain",)).get_content()
        self.assertEqual(html.count("class=\"bc-num\""), 5)  # top 5 only
        self.assertIn("Tin &lt;b&gt;1&lt;/b&gt; &amp; co", html)
        self.assertIn("12/11/2026", plain)
        self.assertIn("Phạm vi: Ở cữ | Nhóm: Dịch vụ mới", plain)
        self.assertIn("7 tin từ 1 quốc gia", plain)
        scope = "Số tin theo phạm vi: Chỉ ở cữ 4 · Chỉ chăm sóc sau sinh 1 · Cả hai 1 · Chưa rõ 1."
        for body in (plain, html):
            self.assertLess(body.index(scope), body.index("Số tin theo nhóm:"))
        self.assertIn("Cần kiểm tra: Chưa có ngày đăng", plain)
        self.assertIn("Trân trọng", plain)
        self.assertEqual([p.get_filename() for p in message.iter_attachments()], ["MediReport-2026-11-09.xlsx"])

    def test_empty_week_still_has_an_email(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            monday = self.snapshot(tmp, [self.record(1, relevance_hint="low")])
            folder, manifest = W.build(monday, jev=FakeJev(scope=0.1), luna=FakeLuna(), out_dir=tmp / "out",
                                       snapshot_dir=tmp, blocklist=set(), history=set(),
                                       cache=screen.Cache(tmp / "c.jsonl"), gated={}, author_country=lambda record: None)
            self.assertEqual(manifest["in_file"], 0)
            self.assertIn("không có tin mới", self.body(folder))
            self.assertTrue((folder / "BC53.xlsx").exists())
            from openpyxl import load_workbook  # 01/12/2026: summary sheet only, as the e-mail says
            book = load_workbook(folder / "BC53.xlsx", read_only=True)
            self.assertEqual(book.sheetnames, ["Tổng hợp kỳ"])
            book.close()
            import dashboard_data
            self.assertEqual(dashboard_data._report_excel_rows(folder / "BC53.xlsx"), [()])

    def test_line_separator_inside_text_keeps_the_record_whole(self):
        # 25/11: a post with a raw U+2028 broke str.splitlines() and the whole week's report.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "items.jsonl"
            rows = [{"title": "dòng một dòng hai"}, {"title": "tin thứ hai\x85"}]
            path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
            self.assertEqual(W.read_jsonl(path), rows)
            cache = Path(tmp) / "cache.jsonl"
            cache.write_text(json.dumps({"key": "k", "answers": {"q": "a b"}}, ensure_ascii=False) + "\n",
                             encoding="utf-8")
            self.assertEqual(screen.Cache(cache).rows, {"k": {"q": "a b"}})


class ScriptCheck(unittest.TestCase):
    def test_reported_number_formats_match_source(self):
        for claim, source in (
            ("1,5 vạn", "1.5万至3万元"),
            ("22.000 và 750.000", "2.2萬元 合計約75萬元"),
            ("40 ngày", "Kırk gün boyunca"),
        ):
            with self.subTest(claim=claim):
                self.assertEqual(W.unsupported_values(claim, source), [])
        self.assertEqual(W.unsupported_values("41 ngày", "Kırk gün boyunca"), ["41"])
        self.assertEqual(W.unsupported_values("40 ngày", "yüz kırk gün boyunca"), ["40"])
        self.assertEqual(W.unsupported_values("95 và 146", "The study did not state sample sizes."), ["95", "146"])

    def test_preserve_source_brand_and_still_reject_glued_prose(self):
        source = "Momcozy鲸灵M9穿戴式吸奶器和 dacco诞福的产品"
        summary = "Bài giới thiệu máy hút sữa Momcozy鲸灵 M9 và thương hiệu dacco诞福."
        self.assertEqual(W.script_problems(self.draft(summary_vi=summary), source), [])
        self.assertTrue(W.script_problems(self.draft(summary_vi=summary + " Bài gọi đây là máyc鲸灵."), source))

    def test_code_repair_can_be_followed_by_semantic_repair(self):
        class Writer:
            stages = []

            def ask(self, stage, prompt, data, schema):
                self.stages.append(stage)
                if stage == "verify":
                    return dict(supported="dự kiến" in data["draft"]["summary_vi"], reason="Nguồn chỉ nói dự kiến.",
                                unsupported_claims=[] if "dự kiến" in data["draft"]["summary_vi"] else ["đã mở cửa"])
                fields = dict(title_vi="Trung tâm chăm sóc sau sinh", specifications="", feedback="",
                              country="", country_evidence="", summary_vi="Trung tâm đã mở cửa.")
                if "source_sentences" not in data:
                    return dict(fields, evidence_quote="trích sai")
                if self.stages.count("verify"):
                    fields["summary_vi"] = "Trung tâm dự kiến mở cửa."
                return dict(fields, evidence_id=data["source_sentences"][0]["id"])

        lead = dict(url="https://a.example/x", kind="article",
                    evidence_excerpt="The care center plans to open.", model_input_allowed=True)
        writer = Writer()
        result = W.write_story(writer, dict(lead=lead, members=[lead]))
        self.assertEqual(result["summary"], "Trung tâm dự kiến mở cửa.")
        self.assertEqual(writer.stages, ["draft", "draft", "verify", "draft", "verify"])
        self.assertEqual(result["draft_rewrites"], 2)

    def test_rewrite_copies_known_passage_instead_of_model_quote(self):
        class Writer:
            def ask(self, stage, prompt, data, schema):
                fields = dict(title_vi="Giá trung tâm ở cữ", summary_vi="Giá lưu trú là 420.000 won.",
                              specifications="", feedback="", country="", country_evidence="")
                if "previous_draft" not in data:
                    return dict(fields, evidence_quote="câu không có trong nguồn")
                self.passage = next(s for s in data["source_sentences"] if "42만원" in s["text"])
                return dict(fields, evidence_id=self.passage["id"])

        lead = dict(url="https://a.example/x", kind="article", evidence_excerpt="일주일 요금은 42만원이다.",
                    model_input_allowed=True)
        writer = Writer()
        result = W.draft_story(writer, dict(lead=lead, members=[lead]))
        self.assertEqual(result["quote"], "일주일 요금은 42만원이다.")
        self.assertEqual(result["quote_url"], lead["url"])
        self.assertEqual(result["problems"], [])
        original_ask = writer.ask

        def wrong_id(stage, prompt, data, schema):
            response = original_ask(stage, prompt, data, schema)
            if "source_sentences" in data:
                response["evidence_id"] = "S9999"
            return response

        writer.ask = wrong_id
        rejected = W.draft_story(writer, dict(lead=lead, members=[lead]))
        self.assertIn("Trích dẫn không khớp nguồn", rejected["problems"])
        self.assertIsNone(rejected["quote_url"])
        # 08/12/2026: both failed attempts are kept for the review page; an unknown sentence id leaves an empty quote.
        steps = [(r["step"], r["empty"], r.get("id_known")) for r in rejected["quote_rejects"]]
        self.assertEqual(steps, [("draft", False, None), ("repair", True, False)])
        self.assertEqual(rejected["quote_rejects"][0]["quote"], "câu không có trong nguồn")
        self.assertEqual(rejected["quote_rejects"][1]["evidence_id"], "S9999")
        self.assertEqual(result["quote_rejects"][0]["step"], "draft")  # repaired drafts keep the first miss too

    def test_rewrite_takes_the_first_known_id_of_a_list(self):
        # 08/12/2026: "S2; S3; S4" left the quote empty in both misses of the golden week 09/11.
        class Writer:
            def ask(self, stage, prompt, data, schema):
                fields = dict(title_vi="Trung tâm mở cửa", summary_vi="Trung tâm mở cửa vào tháng 3.",
                              specifications="", feedback="", country="", country_evidence="")
                if "previous_draft" not in data:
                    return dict(fields, evidence_quote="câu không có trong nguồn")
                return dict(fields, evidence_id="S99; S2; S1")

        lead = dict(url="https://a.example/x", kind="article", model_input_allowed=True,
                    evidence_excerpt="The city said so. The center opens in March.")
        result = W.draft_story(Writer(), dict(lead=lead, members=[lead]))
        self.assertEqual(result["quote"], "The center opens in March.")
        self.assertEqual(result["problems"], [])

    def test_quote_reject_reports_a_loose_match(self):
        sources = {"https://a.example/x": "The center opens in March, says the city."}
        near = W.quote_reject("draft", dict(evidence_quote="“The Center opens in March” — says the city"), "x", sources)
        far = W.quote_reject("draft", dict(evidence_quote="The center closes."), "x", sources)
        self.assertTrue(near["loose_match"])
        self.assertFalse(far["loose_match"])
        self.assertTrue(W.quote_reject("draft", dict(evidence_quote=""), "", sources)["empty"])

    """Việc 38: the written fields must be Vietnamese; original names kept apart are fine."""

    def draft(self, **fields):
        return dict(dict(title_vi="Trung tâm ở cữ mới", summary_vi="Bài viết giới thiệu gói chăm sóc sau sinh.",
                         specifications="", feedback=""), **fields)

    def test_original_names_kept_apart_pass(self):
        ok = self.draft(summary_vi="Bài viết so sánh các 月子中心 (trung tâm ở cữ) và chương trình “אם לאם” tại Givatayim.",
                        specifications="熊猫布布Pro: 1980 nhân dân tệ; 卡乐怡: 98元, lực hút 260mmHg")
        self.assertEqual(W.script_problems(ok), [])

    def test_word_glued_to_other_script_is_caught(self):
        problems = W.script_problems(self.draft(summary_vi="Dự luật về quyền làmพ่อแม่ (cha mẹ) được thảo luận."))
        self.assertEqual(len(problems), 1)
        self.assertIn("lẫn chữ nước ngoài", problems[0])

    def test_field_in_another_language_is_caught(self):
        self.assertIn("Phần phản hồi không viết bằng tiếng Việt",
                      W.script_problems(self.draft(feedback="многие женщины приезжают в состоянии напряжения")))
        self.assertIn("Phần tóm tắt không viết bằng tiếng Việt",
                      W.script_problems(self.draft(summary_vi="文章基于新浪母婴实测数据与品牌排行榜，介绍了吸奶器选购方案。")))
        self.assertIn("Phần tóm tắt không viết bằng tiếng Việt",
                      W.script_problems(self.draft(summary_vi="The study compares breast pumps sold online in 2026 by price and comfort.")))

    def test_failed_script_check_triggers_one_rewrite(self):
        class Writer:
            def __init__(self):
                self.calls = []

            def ask(self, stage, prompt, data, schema):
                self.calls.append(data)
                summary = "Sản phụ được chăm sóc tạiศูนย์ tại Bangkok." if len(self.calls) == 1 else \
                    "Sản phụ được chăm sóc tại trung tâm ở Bangkok."
                evidence = (dict(evidence_id=data["source_sentences"][0]["id"]) if "source_sentences" in data
                            else dict(evidence_quote="care center in Bangkok"))
                return dict(title_vi="Chăm sóc sau sinh", summary_vi=summary,
                            specifications="", feedback="", country="", country_evidence="", **evidence)
        lead = dict(url="https://a.example/x", kind="article", evidence_excerpt="A care center in Bangkok opened.",
                    model_input_allowed=True)
        writer = Writer()
        context = W.draft_story(writer, dict(lead=lead, members=[lead]))
        self.assertEqual(context["rewrites"], 1)
        self.assertEqual(context["problems"], [])
        self.assertIn("lẫn chữ nước ngoài", writer.calls[1]["rejected_because"][0])

    def test_rewrite_receives_won_conversion_from_the_source(self):
        class Writer:
            def ask(self, stage, prompt, data, schema):
                if "previous_draft" in data:
                    self.amounts = data["source_amounts"]
                evidence = (dict(evidence_id=data["source_sentences"][0]["id"]) if "source_sentences" in data
                            else dict(evidence_quote="예산 6억원"))
                return dict(title_vi="Hỗ trợ sau sinh",
                            summary_vi="Huyện dự kiến chi ngân sách 600 triệu won." if "previous_draft" in data
                            else "Huyện dự kiến chi ngân sách 6 tỷ won.",
                            specifications="", feedback="", country="", country_evidence="", **evidence)
        lead = dict(url="https://a.example/x", kind="article",
                    evidence_excerpt="군은 예산 6억원을 들여 연간 산모 400명을 지원할 계획이다.", model_input_allowed=True)
        writer = Writer()
        context = W.draft_story(writer, dict(lead=lead, members=[lead]))
        self.assertEqual(writer.amounts, [{"source": "Bài gốc", "original": "6억원", "won": 600000000}])
        self.assertEqual(context["problems"], [])

    def test_semantic_rejection_gets_one_rewrite_and_reverification(self):
        class Writer:
            def __init__(self):
                self.stages = []

            def ask(self, stage, prompt, data, schema):
                self.stages.append(stage)
                if stage == "verify":
                    return dict(supported="dự kiến" in data["draft"]["summary_vi"], reason="Nguồn chỉ nói dự kiến mở.",
                                unsupported_claims=[] if "dự kiến" in data["draft"]["summary_vi"] else ["đã mở cửa"])
                summary = "Trung tâm dự kiến mở cửa." if "previous_draft" in data else "Trung tâm đã mở cửa."
                evidence = (dict(evidence_id=data["source_sentences"][0]["id"]) if "source_sentences" in data
                            else dict(evidence_quote="plans to open"))
                return dict(title_vi="Trung tâm chăm sóc sau sinh", summary_vi=summary,
                            specifications="", feedback="", country="", country_evidence="", **evidence)
        lead = dict(url="https://a.example/x", kind="article",
                    evidence_excerpt="The care center plans to open.", model_input_allowed=True)
        writer = Writer()
        result = W.write_story(writer, dict(lead=lead, members=[lead]))
        self.assertEqual(result["summary"], "Trung tâm dự kiến mở cửa.")
        self.assertEqual(writer.stages, ["draft", "verify", "draft", "verify"])
        self.assertEqual(result["problems"], [])


class ExcelCells(unittest.TestCase):
    """Sheet 1 cells that filter cleanly (26/11/2026)."""

    def test_scope_language_and_dates(self):
        self.assertEqual(W.scope_cell(["confinement", "postpartum_care"]), "Cả hai")
        self.assertEqual(W.scope_cell(["postpartum_care"]), "Chăm sóc sau sinh")
        self.assertEqual(W.scope_cell([]), W.MISSING)

    def test_scopes_of_option_b(self):  # 26/11/2026: "Cả hai" only when both answers reach 0.7
        f = lambda c, p: W.scopes_of(dict(scope_confinement=c, scope_postpartum=p))
        self.assertEqual(f(0.9, 0.8), ["confinement", "postpartum_care"])
        self.assertEqual(f(0.9, 0.6), ["confinement"])
        self.assertEqual(f(0.55, 0.95), ["postpartum_care"])
        self.assertEqual(f(0.6, 0.2), ["confinement"])
        self.assertEqual(f(0.3, 0.4), ["postpartum_care"])
        self.assertEqual(W.language_label("zh-Hans"), "Tiếng Trung (giản thể)")
        self.assertEqual(W.language_label("xx"), "xx")
        self.assertEqual(W._excel_value(dict(published="2026-11-19"), "published", "date", 1), date(2026, 11, 19))
        self.assertEqual(W._excel_value(dict(published=W.MISSING), "published", "date", 1), W.MISSING)
        self.assertIsNone(W._excel_value(dict(score=None), "score", "score", 1))
        self.assertEqual(W._excel_value({}, "stt", "int", 7), 7)
        self.assertEqual(W._estimated_lines(dict(title="ngắn")), 1)
        self.assertGreater(W._estimated_lines(dict(specifications="x" * 2000)) * W.LINE_PT, W.MAX_ROW_PT)

    def test_dashboard_reads_new_and_old_rows_alike(self):
        import dashboard_data
        new = dashboard_data._sheet_row(dict(published=datetime(2026, 11, 19), scopes="Cả hai"))
        old = dashboard_data._sheet_row(dict(published="2026-11-19", scopes="Ở cữ, Chăm sóc sau sinh"))
        self.assertEqual(new, old)


if __name__ == "__main__":
    unittest.main()


def test_source_text_decodes_entities_and_drops_cut_entities():
    # 23/11/2026: a search snippet cut inside "&amp;" reached a summary as "Miz Women&ap ...".
    from baseline import clean_source_text
    assert clean_source_text("bổ sung Miz Women&ap ... và rest &amp; recovery") == "bổ sung Miz Women… và rest & recovery"
    row = dict(title="Rest &amp; recovery", evidence_excerpt="Miz Women&ap ...", model_input_allowed=True, kind="article")
    assert evidence_for(row) == ("Rest & recovery\nMiz Women…", "excerpt")


def test_drafts_do_not_keep_the_prompt_word_evidence():
    assert W.plain_source_word("Theo evidence, bé điều trị 82 ngày.") == "Theo bài viết, bé điều trị 82 ngày."
    assert W.plain_source_word("Tấm lót. Evidence nêu loại 60×90 cm.") == "Tấm lót. Bài viết nêu loại 60×90 cm."
    assert W.plain_source_word("trong khi evidence nêu một phần tư") == "trong khi bài viết nêu một phần tư"
    # An English title quoted in the summary is left alone.
    assert W.plain_source_word("Evidence from Pooled NFHS Data") == "Evidence from Pooled NFHS Data"
