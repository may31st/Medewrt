"""Kite (chatbot.py), bản không Jev: lọc, tìm, kiểm chứng, từ chối, xuất file. Không gọi mô hình hay API thật."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import numpy as np

import chatbot as C


def fake_embed(texts):
    out = []
    for t in texts:
        v = np.zeros(C.EMBED_DIM, dtype=np.float32)
        for w in C.fold(t).split():
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % C.EMBED_DIM] += 1
        out.append(v.tolist())
    return out


def story(sid, week, rank, title, summary, country="Hàn Quốc", code="KR", dimension="Dịch vụ mới", scopes=("Ở cữ",), excerpt=""):
    return dict(id=sid, week=week, rank=rank, title=title, summary=summary, dimension=dimension, scopes=list(scopes),
                scope_kind="Chỉ ở cữ", country=country, country_code=code, language="ko", url=f"https://example.org/{sid}",
                links=[], published=week, observed=week, independent=1, score=80, specifications="", feedback="",
                check=[], groups=["Search engine"], themes=C.dd.themes_of(dict(title=title, summary=summary)),
                evidence={"original_title": title}, _excerpt=excerpt)


STORIES = [
    story("a" * 64, "2026-11-16", 1, "Trung tâm ở cữ công lập Sokcho thu 1,82 triệu won cho 2 tuần",
          "Trung tâm ở cữ công lập tại Sokcho thu 1,82 triệu won cho 2 tuần, khoảng một nửa cơ sở tư nhân.",
          excerpt="속초 공공산후조리원 이용료는 2주 182만원으로 민간의 절반 수준이다."),
    story("b" * 64, "2026-11-09", 3, "Nhật Bản mở rộng dịch vụ chăm sóc sau sinh tại nhà",
          "Một số địa phương ở Nhật Bản mở rộng thăm khám tại nhà cho mẹ sau sinh.", country="Nhật Bản", code="JP",
          dimension="Thị trường & chuyên môn", scopes=("Chăm sóc sau sinh",)),
    story("c" * 64, "2026-11-16", 2, "Việt Nam: bệnh viện mở dịch vụ chăm sóc sau sinh tại nhà",
          "Một bệnh viện ở TP.HCM mở dịch vụ chăm sóc mẹ sau sinh tại nhà.", country="Việt Nam", code="VN",
          dimension="Dịch vụ mới", scopes=("Chăm sóc sau sinh",)),
]


def make_index(path):
    db = sqlite3.connect(path)
    db.executescript(C.SCHEMA)
    vectors = fake_embed([C._story_text(s) for s in STORIES])
    for s, v in zip(STORIES, vectors):
        data = {k: x for k, x in s.items() if k != "_excerpt"}
        body = C._story_body(s, s["_excerpt"])
        db.execute("insert into stories values (?,?,?,?,?,?,?,?)", (s["id"], s["week"], s["rank"], json.dumps(data, ensure_ascii=False),
                                                                    s["_excerpt"], "excerpt" if s["_excerpt"] else "title", "[]", body))
        db.execute("insert into fts(id, body) values (?,?)", (s["id"], body))
        db.execute("insert into vectors values (?,?,?)", (s["id"], "h", np.asarray(v, dtype=np.float32).tobytes()))
    db.execute("insert into meta values ('stamp','test')")
    db.execute("insert into meta values ('built_at',?)", (path,))
    db.commit()
    db.close()


def route(**kw):
    r = dict(intent="search", refusal="none", query="", keywords=[], countries=[], scopes=[], dimensions=[], themes=[],
             period="all", n_weeks=0, date_from="", date_to="", item_rank=0, clarify="")
    r.update(kw)
    return r


class FakeLuna:
    """Trả lời theo từng stage; ghi lại các lần gọi như Luna thật."""
    def __init__(self, **answers):
        self.answers, self.calls, self.seen = answers, [], {}

    def ask(self, stage, prompt, data, schema, max_output_tokens=800):
        self.seen[stage] = data
        self.calls.append(dict(stage=stage, status="ok", elapsed_ms=1, estimated_usd=0.0001))
        a = self.answers[stage]
        return a(data) if callable(a) else a


class Helpers(unittest.TestCase):
    def test_numbers_ignore_separators(self):
        self.assertEqual(C.unsupported_numbers("giá 3.200.000 won", "가격 3,200,000원"), [])
        self.assertEqual(C.unsupported_numbers("giá 3.500.000 won", "가격 3,200,000원"), ["3500000"])

    def test_numbers_match_fullwidth_digits_in_japanese_sources(self):
        excerpt = "２０２７年２月に開設。助産師が２４時間常駐。１００戸、５棟。"
        self.assertEqual(C.unsupported_numbers("Mở tháng 2/2027, 24 giờ, 100 căn và 5 tòa", excerpt), [])
        self.assertEqual(C.unsupported_numbers("Túc trực 48 giờ", excerpt), ["48"])

    def test_numbers_written_as_words_in_the_source(self):
        # 09/12/2026: "Eight women were interviewed" -> "8 phụ nữ" không còn bị bỏ là số không có trong nguồn.
        self.assertEqual(C.unsupported_numbers("Có 8 phụ nữ được phỏng vấn.", "Eight women were interviewed"), [])
        self.assertEqual(C.unsupported_numbers("Có 8 phụ nữ.", "Tám phụ nữ tham gia"), [])
        self.assertEqual(C.unsupported_numbers("Có 9 người.", "eighteen women"), ["9"])
        # bỏ dấu thì "tâm", "sau" trùng "tám", "sáu": tiếng Việt chỉ so trên chữ còn dấu
        self.assertEqual(C.unsupported_numbers("Có 8 trung tâm, 6 gói.", "trung tâm chăm sóc sau sinh"), ["6", "8"])
        self.assertEqual(C.unsupported_numbers("Có 5 phụ nữ.", "năm 2026"), ["5"])  # "năm" không tính là số

    def test_regions_are_fixed_by_code(self):
        # 09/12/2026 (chủ dự án): "châu Âu" không gồm Nga, Thổ Nhĩ Kỳ; "gần đây" là kỳ mới nhất.
        codes = ["KR", "JP", "DE", "FR", "GB", "RU", "TR", "NO", "US"]
        europe = C.tighten(route(countries=["DE", "RU", "TR"]), "Tin về nghỉ thai sản ở châu Âu", codes)
        self.assertEqual(europe["countries"], ["DE", "FR", "GB", "NO"])
        mixed = C.tighten(route(countries=["DE", "JP"]), "Châu Âu và Nhật Bản có gì mới?", codes)
        self.assertEqual(mixed["countries"], ["DE", "FR", "GB", "JP", "NO"])
        self.assertEqual(C.tighten(route(countries=[]), "Tin EU về chăm sóc sau sinh", codes)["countries"], ["DE", "FR"])
        self.assertEqual(C.tighten(route(countries=["KR"]), "Giá ở Hàn Quốc", codes)["countries"], ["KR"])
        self.assertEqual(C.tighten(route(period="all"), "Ứng dụng nào ra mắt gần đây?", codes)["period"], "latest_week")

    def test_quote_must_be_in_source(self):
        self.assertTrue(C.quote_in("2주 182만원으로", "이용료는 2주 182만원으로 민간의"))
        self.assertFalse(C.quote_in("2주 200만원", "이용료는 2주 182만원으로 민간의"))
        self.assertFalse(C.quote_in("ab", "ab"))  # quá ngắn để là câu trích

    def test_period_is_computed_by_code(self):
        weeks = ["2026-10-26", "2026-11-02", "2026-11-09", "2026-11-16"]
        today = date(2026, 11, 26)
        self.assertEqual(C.resolve_period(route(period="latest_week"), weeks, today)[:2], ("2026-11-16", "2026-11-16"))
        self.assertEqual(C.resolve_period(route(period="last_n_weeks", n_weeks=2), weeks, today)[:2], ("2026-11-09", "2026-11-16"))
        self.assertEqual(C.resolve_period(route(period="last_month"), weeks, today)[:2], ("2026-09-28", "2026-10-31"))
        self.assertEqual(C.resolve_period(route(period="last_quarter"), weeks, today)[:2], ("2026-06-29", "2026-09-30"))
        self.assertEqual(C.resolve_period(route(period="this_quarter"), weeks, date(2026, 1, 5))[:2], ("2025-12-29", "2026-03-31"))

    def test_router_filters_are_tightened(self):
        r = C.tighten(route(dimensions=["Thị trường & chuyên môn"], themes=["price"], countries=["KR", "JP", "VN"]),
                      "Giá trung tâm ở cữ ở Hàn Quốc?", ["KR", "JP", "VN"])
        self.assertEqual(r["dimensions"], [])  # người dùng không nhắc chiều nào
        self.assertEqual(r["themes"], [])      # tìm kiếm không lọc theo chủ đề
        self.assertEqual(r["countries"], [])   # gần hết các nước = không lọc
        kept = C.tighten(route(intent="stats", dimensions=["Sản phẩm & công nghệ"], themes=["pump"]), "đếm tin sản phẩm máy hút sữa", ["KR"])
        self.assertEqual((kept["dimensions"], kept["themes"]), (["Sản phẩm & công nghệ"], ["pump"]))

    def test_points_without_real_sources_or_numbers_are_dropped(self):
        stories = {s["id"]: dict(s, excerpt=s["_excerpt"]) for s in STORIES}
        short = {"S1": "a" * 64}
        kept, dropped = C.check_points({"points": [
            dict(text="Sokcho thu 1,82 triệu won cho 2 tuần.", sources=["S1"]),
            dict(text="Sokcho thu 2,5 triệu won.", sources=["S1"]),
            dict(text="Một ý không có nguồn thật.", sources=["S9"]),
        ]}, short, stories)
        self.assertEqual([p["text"] for p in kept], ["Sokcho thu 1,82 triệu won cho 2 tuần."])
        self.assertEqual(sorted(d["reason"] for d in dropped), ["no_source", "number_not_in_source"])


class Bot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "index.sqlite3")
        make_index(self.path)
        self.exports = mock.patch.object(C, "EXPORTS", Path(self.tmp.name) / "exports")
        self.exports.start()

    def tearDown(self):
        self.exports.stop()
        C._vector_memo.clear()
        self.tmp.cleanup()

    def bot(self, luna):
        return C.Chatbot("luna", luna=luna, embed=fake_embed, index_path=self.path, today=date(2026, 11, 26))

    def test_search_cites_and_drops_unverified_points(self):
        def answer(data):
            ids = {s["title"]: s["id"] for s in data["stories"]}
            sid = next(i for t, i in ids.items() if "Sokcho" in t)
            return dict(summary="Có giá ở Sokcho.", missing="",
                        points=[dict(text="Sokcho thu 1,82 triệu won cho 2 tuần.", sources=[sid]),
                                dict(text="Sokcho là trung tâm rẻ nhất Hàn Quốc.", sources=[sid])])
        luna = FakeLuna(chat_route=route(query="giá trung tâm ở cữ", keywords=["trung tâm ở cữ"], countries=["KR"]),
                        chat_answer=answer,
                        chat_verify=dict(verdicts=[dict(index=0, verdict="supported"), dict(index=1, verdict="unsupported")]))
        o = self.bot(luna).ask("Giá trung tâm ở cữ ở Hàn Quốc?")
        self.assertEqual(o["intent"], "search")
        self.assertEqual([p["text"] for p in o["answer"]["points"]], ["Sokcho thu 1,82 triệu won cho 2 tuần."])
        self.assertEqual(o["refs"][0]["id"], "a" * 64)
        self.assertEqual(o["dropped"][0]["reason"], "unsupported")
        self.assertEqual([c["stage"] for c in o["calls"]], ["chat_route", "chat_answer", "chat_verify"])
        self.assertTrue(all(s["country"] == "Hàn Quốc" for s in luna.seen["chat_answer"]["stories"]))
        again = self.bot(FakeLuna()).ask("Giá trung tâm ở cữ ở Hàn Quốc?")  # bộ nhớ đệm: không gọi mô hình
        self.assertTrue(again["cached"])
        self.assertEqual(again["cost_usd"], 0)

    def test_failed_write_is_not_cached(self):
        # 09/12/2026: "Kite chưa soạn xong..." từng được lưu đệm, nên "hãy hỏi lại" trả lại đúng lỗi đó.
        from luna import ModelError

        def broken(data):
            raise ModelError("Luna lỗi tạm thời")
        o = self.bot(FakeLuna(chat_route=route(intent="item_question"), chat_item=broken)).ask("Giá bao nhiêu?", item_id="a" * 64)
        self.assertIn("chưa soạn xong", o["notice"])
        luna = FakeLuna(chat_route=route(intent="item_question"),
                        chat_item=dict(found=True, answer="Trung tâm thu 1,82 triệu won cho 2 tuần.",
                                       quotes=[dict(quote="2주 182만원으로", translation="182 vạn won cho 2 tuần")]),
                        chat_verify=dict(verdicts=[dict(index=0, verdict="supported")]))
        again = self.bot(luna).ask("Giá bao nhiêu?", item_id="a" * 64)
        self.assertFalse(again["cached"])
        self.assertTrue(again["answer"]["points"])
        self.assertTrue(self.bot(FakeLuna()).ask("Giá bao nhiêu?", item_id="a" * 64)["cached"])  # câu trả lời tốt thì lưu

    def test_refusals_never_reach_the_answer_step(self):
        for refusal in ("medical_advice", "strategy_advice"):
            luna = FakeLuna(chat_route=route(intent="out_of_scope", refusal=refusal))
            o = self.bot(luna).ask(f"câu hỏi {refusal}")
            self.assertEqual(o["intent"], "out_of_scope")
            self.assertEqual(o["notice"], C.REFUSALS[refusal])
            self.assertEqual([c["stage"] for c in o["calls"]], ["chat_route"])

    def test_item_question_keeps_only_real_quotes(self):
        luna = FakeLuna(chat_route=route(intent="item_question"),
                        chat_item=dict(found=True, answer="Trung tâm thu 1,82 triệu won cho 2 tuần.",
                                       quotes=[dict(quote="2주 182만원으로", translation="182 vạn won cho 2 tuần"),
                                               dict(quote="2주 300만원", translation="bịa")]),
                        chat_verify=dict(verdicts=[dict(index=0, verdict="supported")]))
        o = self.bot(luna).ask("Giá bao nhiêu?", item_id="a" * 64)
        self.assertEqual(o["intent"], "item_question")
        self.assertEqual([q["quote"] for q in o["quotes"]], ["2주 182만원으로"])
        self.assertEqual(o["dropped"][0]["reason"], "quote_not_in_source")

    def test_item_translates_foreign_prose_and_preserves_the_original_quote(self):
        quote = "속초 공공산후조리원 이용료는 2주 182만원으로 민간의 절반 수준이다."
        claim = "공공산후조리원의 이용료는 2주 182만원이다."
        translated = "Trung tâm ở cữ công lập thu 182 vạn won cho 2 tuần."
        reply = dict(found=True, points=[dict(text=claim, source_ids=["S1"]),
                                         dict(text="Nguồn nói về cơ sở ở cữ tại Sokcho (속초).", source_ids=["S1"])],
                     quotes=[dict(quote=quote, translation=quote)])
        luna = FakeLuna(chat_route=route(intent="item_question"), chat_item=reply,
                        chat_item_vi=dict(translations=[dict(index=0, text=translated), dict(index=1, text=translated)]),
                        chat_verify=dict(verdicts=[dict(index=0, verdict="supported"), dict(index=1, verdict="supported")]))
        o = self.bot(luna).ask("Tin nêu những thông tin và con số nào?", item_id="a" * 64)
        self.assertEqual([p["text"] for p in o["answer"]["points"]], [translated, reply["points"][1]["text"]])
        self.assertEqual(o["quotes"], [dict(quote=quote, translation=translated)])
        self.assertEqual(len(luna.seen["chat_item_vi"]["fragments"]), 2)
        self.assertEqual(luna.seen["chat_verify"]["claims"][0]["text"], translated)

    def test_item_hides_foreign_prose_if_translation_fails(self):
        quote = "속초 공공산후조리원 이용료는 2주 182만원으로 민간의 절반 수준이다."
        foreign = "東京都大田区の施設を開設する計画です。"
        luna = FakeLuna(chat_route=route(intent="item_question"),
                        chat_item=dict(found=True, points=[dict(text=foreign, source_ids=["S1"])],
                                       quotes=[dict(quote=quote, translation=quote)]),
                        chat_item_vi=dict(translations=[dict(index=0, text=foreign)]))
        o = self.bot(luna).ask("Nguồn nêu gì?", item_id="a" * 64)
        self.assertEqual(o["answer"]["points"], [])
        self.assertEqual(o["quotes"], [dict(quote=quote, translation="")])
        self.assertIn("tiếng Việt", o["notice"])
        self.assertNotIn(foreign, str(o["dropped"]))
        self.assertNotIn("chat_verify", luna.seen)

    def test_item_question_without_answer_says_missing(self):
        luna = FakeLuna(chat_route=route(intent="item_question"), chat_item=dict(found=False, answer="", quotes=[]))
        o = self.bot(luna).ask("Có giá gói 14 ngày không?", item_id="a" * 64)
        self.assertTrue(o["notice"].startswith(C.MISSING))
        self.assertEqual(o["answer"]["points"], [])

    def test_item_drops_unverified_claim_independently(self):
        luna = FakeLuna(chat_route=route(intent="item_question"),
                        chat_item=dict(found=True, quotes=[], points=[
                            dict(text="Trung tâm thu 1,82 triệu won cho 2 tuần.", source_ids=["S1"]),
                            dict(text="Trung tâm rẻ nhất Hàn Quốc.", source_ids=["S1"]),
                        ]),
                        chat_verify=dict(verdicts=[dict(index=0, verdict="supported"),
                                                   dict(index=1, verdict="unsupported")]))
        answer = self.bot(luna).ask("Giá bao nhiêu và có rẻ nhất không?", item_id="a" * 64)
        self.assertEqual(answer["answer"]["points"], [dict(text="Trung tâm thu 1,82 triệu won cho 2 tuần.", refs=[1])])
        self.assertEqual(answer["dropped"][0]["reason"], "unsupported")

    def test_compare_countries_is_counted_by_code_with_vietnam_coverage(self):
        luna = FakeLuna(chat_route=route(intent="compare_countries", keywords=["tại nhà"]))
        o = self.bot(luna).ask("So sánh số tin chăm sóc sau sinh tại nhà giữa các nước, kể cả Việt Nam")
        self.assertEqual(o["stats"]["total"], 2)
        self.assertEqual({c["name"] for c in o["stats"]["by_country"]}, {"Nhật Bản", "Việt Nam"})
        self.assertEqual(o["stats"]["vietnam"]["matched"], 1)
        self.assertIn("quá ít để so sánh", o["stats"]["vietnam"]["note"])  # chỉ 1 tin Việt Nam trong kho
        self.assertNotIn("cơ hội", json.dumps(o, ensure_ascii=False))

    def test_export_writes_a_workbook_and_guards_the_download_name(self):
        luna = FakeLuna(chat_route=route(intent="export", countries=["KR"]))
        o = self.bot(luna).ask("Xuất Excel tin Hàn Quốc")
        self.assertEqual(o["export"]["rows"], 1)
        self.assertRegex(o["export"]["file"], r"^MediReport-tong-hop-\d{8}-\d{6}-[0-9a-f]{6}\.xlsx$")
        from io import BytesIO
        path = C.export_path(o["export"]["file"])
        suffix = path.name.split("-")[3]
        requested_on = datetime.strptime(suffix, "%Y%m%d").date()
        self.assertEqual(C.export_download_name(path.name, path.read_bytes()),
                         f"MediReport_Hàn Quốc_{requested_on}.xlsx")
        from openpyxl import load_workbook
        book = load_workbook(C.export_path(o["export"]["file"]))
        self.assertEqual(book.sheetnames, ["Tổng quan", "Tin"])
        news = book["Tin"]
        self.assertEqual(news.max_row, 2)
        self.assertEqual(news.freeze_panes, "C2")
        headers = [c.value for c in news[1]]
        table, = news.tables.values()
        self.assertEqual(table.ref, news.dimensions)
        hidden = {c.colId for c in table.autoFilter.filterColumn if c.hiddenButton}
        self.assertEqual({h for i, h in enumerate(headers) if i not in hidden},
                         {"Chiều thông tin", "Quốc gia", "Phạm vi"})
        cells = dict(zip(headers, news[2]))
        self.assertEqual(cells["Quốc gia"].value, "Hàn Quốc")
        self.assertEqual(cells["Ngày đăng"].value, datetime(2026, 11, 16))
        self.assertEqual(cells["Ngày đăng"].number_format, "dd/mm/yyyy")
        self.assertEqual(cells["Link gốc"].value, "Mở link")
        self.assertEqual(cells["Link gốc"].hyperlink.target, STORIES[0]["url"])
        for bad in ("../.env", "BC53.xlsx", "BC53-tong-hop-20261126-000000-zzzzzz.xlsx"):
            with self.assertRaises(FileNotFoundError):
                C.export_path(bad)

    def test_export_preserves_related_links_and_wraps_long_text(self):
        from openpyxl import load_workbook

        first = "https://example.org/" + "a" * 500
        second = "https://example.org/related"
        row = dict(STORIES[0], scopes=["Chăm sóc sau sinh", "Ở cữ"],
                   links=[first, second], check=["Cần đối chiếu nguồn. " * 24],
                   title="=Tiêu đề lưu dưới dạng văn bản", published="")
        single = dict(STORIES[1], links=[second])
        filters = dict(period="4 tuần gần nhất", countries=[], scopes=[], dimensions=[], themes=[], keywords=[])
        export = C.export_xlsx([row, single, STORIES[2]], filters, {"note": "3 tin khớp."}, "Xuất Excel")
        news = load_workbook(C.export_path(export["file"]))["Tin"]
        cells = {header.value: cell for header, cell in zip(news[1], news[2])}
        self.assertEqual(cells["Phạm vi"].value, "Cả hai")
        self.assertEqual(cells["Ngày đăng"].value, C.MISSING)
        self.assertEqual(cells["Tiêu đề"].value, row["title"])
        self.assertEqual(cells["Tiêu đề"].data_type, "s")
        self.assertEqual([h for h in cells if h.startswith("Link cùng nội dung")], ["Link cùng nội dung"])
        related = cells["Link cùng nội dung"]
        self.assertEqual(related.value, "Mở link 2\nLink 3 ở cuối bảng")
        self.assertTrue(related.alignment.wrap_text)
        self.assertEqual(related.hyperlink.target, first)
        self.assertFalse(related.hyperlink.location)
        group_row = next(r for r in range(5, news.max_row + 1) if news.cell(r, 1).value)
        self.assertEqual(news.cell(group_row, 1).value, f"{row['rank']}. {row['title']}")
        self.assertEqual(
            [(news[f"B{group_row + i}"].value, news[f"B{group_row + i}"].hyperlink.target) for i in (1, 2)],
            [("Mở link 2", first), ("Mở link 3", second)],
        )
        self.assertEqual(news.cell(3, related.column).value, "Mở link 2")
        self.assertEqual(news.cell(3, related.column).hyperlink.target, second)
        self.assertIsNone(news.cell(4, related.column).hyperlink)
        table, = news.tables.values()
        self.assertEqual(table.ref, "A1:K4")
        self.assertEqual(cells["Cần kiểm tra"].value, row["check"][0])
        self.assertTrue(cells["Cần kiểm tra"].alignment.wrap_text)

    def test_message_guards(self):
        with self.assertRaises(C.ChatError):
            self.bot(FakeLuna()).ask("   ")
        with self.assertRaises(C.ChatError):
            self.bot(FakeLuna()).ask("x" * (C.MAX_MESSAGE + 1))

    def test_followup_uses_resolved_question_for_search_and_keeps_filters(self):
        def classify(data):
            self.assertEqual(data["previous"], {"dimensions": ["Dịch vụ mới"], "countries": ["KR"]})
            self.assertEqual(data["recent_turns"][0]["question"], "Có dịch vụ mới nào ở Hàn Quốc?")
            return route(query="trung tâm ở cữ", keywords=["trung tâm ở cữ"], countries=["KR"],
                         dimensions=["Dịch vụ mới"], period="latest_week",
                         resolved_question="Dịch vụ mới ở Hàn Quốc tuần mới nhất về trung tâm ở cữ?")

        luna = FakeLuna(chat_route=classify, chat_answer=dict(summary="", missing="", points=[]))
        history = [{"question": "Có dịch vụ mới nào ở Hàn Quốc?", "intent": "search"}]
        out = self.bot(luna).ask("còn tuần mới nhất?", state={"filters": {"dimensions": ["Dịch vụ mới"],
                                                                        "countries": ["KR"]}}, history=history)
        self.assertEqual(out["interpreted"]["dimensions"], ["Dịch vụ mới"])
        self.assertIn("Dịch vụ mới ở Hàn Quốc", luna.seen["chat_answer"]["question"])

    def jev_bot(self, luna, jev):
        self.jev_cache = mock.patch.object(C, "JEV_CACHE", Path(self.tmp.name) / "jev.sqlite3")
        self.jev_cache.start()
        self.addCleanup(self.jev_cache.stop)
        return C.Chatbot("jev", luna=luna, jev=jev, embed=fake_embed, index_path=self.path, today=date(2026, 11, 26))

    def test_jev_gate_abstains_without_calling_the_writer(self):
        luna = FakeLuna(chat_route=route(query="giá ở cữ Mông Cổ", keywords=["Mông Cổ"]))
        o = self.jev_bot(luna, FakeJev(relevance=0.05)).ask("Giá ở cữ ở Mông Cổ?")
        self.assertTrue(o["notice"].startswith(C.MISSING))
        self.assertFalse(o["retrieval"]["gate"]["passed"])
        self.assertEqual([c["stage"] for c in luna.calls], ["chat_route"])  # Luna không viết khi cổng chặn

    def test_jev_search_judges_content_without_already_applied_period_filters(self):
        question = "Tìm tin về Sokcho tại Hàn Quốc trong tuần 16/11/2026."
        luna = FakeLuna(chat_route=route(query="Sokcho", keywords=["Sokcho"], countries=["KR"], period="latest_week"),
                        chat_answer=dict(summary="", missing="", points=[]))
        with mock.patch.object(C, "jev_relevance", return_value={"a" * 64: 0.9}) as relevance:
            out = self.jev_bot(luna, FakeJev()).ask(question)
        self.assertEqual(relevance.call_args.args[1], "Sokcho")
        self.assertTrue(out["retrieval"]["gate"]["passed"])
        self.assertEqual(luna.seen["chat_answer"]["question"], question)

    def test_jev_reranks_and_settles_claims(self):
        def answer(data):
            sid = next(s["id"] for s in data["stories"] if "Sokcho" in s["title"])
            return dict(summary="", missing="", points=[dict(text="Sokcho thu 1,82 triệu won cho 2 tuần.", sources=[sid]),
                                                        dict(text="Sokcho rẻ nhất Hàn Quốc.", sources=[sid])])
        luna = FakeLuna(chat_route=route(query="giá trung tâm ở cữ", keywords=["trung tâm ở cữ"]), chat_answer=answer,
                        chat_verify=dict(verdicts=[dict(index=0, verdict="unsupported")]))
        jev = FakeJev(relevance=lambda text: 0.9 if "Sokcho" in text else 0.2,
                      verify=lambda summary: dict(unsupported=0.05, contradicts=0.02, overclaim=0.1) if "1,82" in summary
                      else dict(unsupported=0.5, contradicts=0.1, overclaim=0.2))
        o = self.jev_bot(luna, jev).ask("Giá trung tâm ở cữ?")
        self.assertEqual(o["retrieval"]["ranking"][0]["id"], "a" * 64)          # Jev đưa tin Sokcho lên đầu
        self.assertEqual([p["text"] for p in o["answer"]["points"]], ["Sokcho thu 1,82 triệu won cho 2 tuần."])
        self.assertEqual(o["dropped"][0]["reason"], "unsupported")             # ý lưng chừng: Luna xét và bỏ
        self.assertEqual([c["stage"] for c in luna.calls], ["chat_route", "chat_answer", "chat_verify"])
        self.assertTrue(any(c["stage"] == "chat_relevance_batch" for c in jev.calls))

    def test_jev_errors_fall_back_to_rrf_order(self):
        def answer(data):
            return dict(summary="", missing="", points=[dict(text="Có tin về Sokcho.", sources=[data["stories"][0]["id"]])])
        luna = FakeLuna(chat_route=route(query="giá trung tâm ở cữ", keywords=["trung tâm ở cữ"]), chat_answer=answer,
                        chat_verify=dict(verdicts=[dict(index=0, verdict="supported")]))
        o = self.jev_bot(luna, FakeJev(fail=True)).ask("Giá trung tâm ở cữ?")
        self.assertTrue(o["retrieval"]["gate"]["passed"])  # Jev lỗi: không chặn, giữ thứ tự RRF, Luna kiểm thay
        self.assertEqual(len(o["answer"]["points"]), 1)


class FakeJev:
    """Trả lời như Jev cho hai loại câu: liên quan (chat_relevance_batch) và kiểm chứng (screen.VERIFY)."""
    model = "fake-jev"

    def __init__(self, relevance=0.9, verify=None, fail=False):
        self.relevance, self.verify, self.fail, self.calls = relevance, verify, fail, []

    def call(self, stage, state, questions):
        self.calls.append(dict(stage=stage, status="ok", elapsed_ms=1, estimated_usd=0.00001))
        if self.fail:
            from luna import ModelError
            raise ModelError("Jev lỗi (giả)")
        if "stories" in state:
            rel = self.relevance
            return {k: dict(type="noul", noul=rel(json.dumps(state["stories"][k], ensure_ascii=False)) if callable(rel) else rel)
                    for k in questions}
        v = self.verify(state["summary"]) if self.verify else dict(unsupported=0.05, contradicts=0.05, overclaim=0.05)
        return {k: dict(type="noul", noul=v[k]) for k in questions}


class HighlightQuestions(unittest.TestCase):
    """08/12/2026: "Top 5 tin tuần 26/10", "tin nổi bật" lấy tin theo xếp hạng của báo cáo, không qua cổng Jev."""

    def test_topic_free_highlights_ask_for_report_rank(self):
        brief = dict(intent="brief", keywords=[], query="")
        self.assertEqual(C.highlight_count("Top 5 tin tuần 26/10", brief), 5)
        self.assertEqual(C.highlight_count("Tóm tắt 3 tin nổi bật kỳ 02/11/2026", brief), 3)
        self.assertEqual(C.highlight_count("Tin nổi bật nhất kỳ này", brief), 5)

    def test_a_topic_keeps_the_normal_search(self):
        self.assertIsNone(C.highlight_count("Top 5 tin về giá dịch vụ ở cữ", dict(intent="brief", keywords=["giá"], query="")))
        self.assertIsNone(C.highlight_count("Tin nổi bật", dict(intent="brief", keywords=[], query="", themes=["price"])))
        self.assertIsNone(C.highlight_count("Top 5 tin", dict(intent="search", keywords=[], query="")))
        self.assertIsNone(C.highlight_count("Tóm tắt tuần này", dict(intent="brief", keywords=[], query="")))

    def test_report_rank_orders_by_rank_then_newest_week(self):
        pool = [dict(id="a", rank=2, week="2026-11-23"), dict(id="b", rank=1, week="2026-11-16"),
                dict(id="c", rank=1, week="2026-11-23"), dict(id="d", rank=None, week="2026-11-30")]
        self.assertEqual([s["id"] for s in C.by_report_rank(pool)], ["c", "b", "a", "d"])

    def test_vietnamese_dates_are_day_first(self):
        today = date(2026, 12, 8)
        self.assertEqual(C.message_dates("Tóm tắt kỳ 02/11/2026", {}, today), ("2026-11-02", "2026-11-08"))
        self.assertEqual(C.message_dates("Top 5 tin tuần 26/10", {}, today), ("2026-10-26", "2026-11-01"))
        self.assertEqual(C.message_dates("Tin từ 01/09 đến 15/09", {}, today), ("2026-09-01", "2026-09-15"))
        self.assertEqual(C.message_dates("Tin tuần 29/12", {}, today), ("2025-12-29", "2026-01-04"))
        self.assertIsNone(C.message_dates("Tin tháng 9/2026", {}, today))
        self.assertIsNone(C.message_dates("Tin ngày 31/02", {}, today))


if __name__ == "__main__":
    unittest.main()
