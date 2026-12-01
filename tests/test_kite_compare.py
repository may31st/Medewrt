"""Kite 02/12/2026: so sánh hai kỳ, kỳ trước, trả lời nhanh, chỉ mục dựng nền. Không gọi mô hình thật."""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import chatbot as C
from test_chatbot import FakeLuna, fake_embed, make_index, route

WEEKS = ["2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23"]


class Spans(unittest.TestCase):
    def test_default_named_weeks_and_n_weeks(self):
        today = date(2026, 12, 2)
        self.assertEqual(C.compare_spans({}, WEEKS, "So sánh kỳ này với kỳ trước", today), (["2026-11-16"], ["2026-11-23"]))
        self.assertEqual(C.compare_spans({}, WEEKS, "Tuần 9/11 so với tuần 23/11", today), (["2026-11-09"], ["2026-11-23"]))
        self.assertEqual(C.compare_spans({}, WEEKS, "tuần 23/11 và 16/11", today), (["2026-11-16"], ["2026-11-23"]))
        self.assertEqual(C.compare_spans({}, WEEKS, "2 tuần gần nhất so với 2 tuần trước đó", today),
                         (["2026-11-02", "2026-11-09"], ["2026-11-16", "2026-11-23"]))
        self.assertEqual(C.compare_spans({}, WEEKS[:1], "kỳ này so với kỳ trước", today), ([], ["2026-11-02"]))

    def test_period_words_are_decided_by_code(self):
        r = C.tighten(route(intent="stats", period="all"), "So sánh số tin kỳ này với kỳ trước", ["KR"])
        self.assertEqual(r["intent"], "compare_periods")
        r = C.tighten(route(intent="stats", period="last_quarter"), "Kỳ trước có bao nhiêu tin về Hàn Quốc?", ["KR"])
        self.assertEqual((r["intent"], r["period"]), ("stats", "previous_week"))
        r = C.tighten(route(intent="compare_countries", countries=["KR", "JP"]), "So sánh số tin giữa Hàn Quốc và Nhật Bản", ["KR", "JP", "VN"])
        self.assertEqual(r["intent"], "compare_countries")
        self.assertEqual(C.resolve_period(dict(period="previous_week"), WEEKS)[:2], ("2026-11-16", "2026-11-16"))

    def test_quick_replies(self):
        for q in ("xin chào", "bạn có chức năng gì", "bạn có thể xuất file excel không", "Kite giúp được gì?"):
            self.assertEqual(C.quick_reply(q)["intent"], "help", q)
        self.assertIn("quy đổi", C.quick_reply("1,5 triệu won là bao nhiêu tiền việt")["notice"])
        for q in ("bạn có thể tìm tin về Nhật không", "hướng dẫn chăm sóc sau sinh mới của Na Uy", "cách dùng máy hút sữa",
                  "Chào, tin mới về Hàn Quốc?"):
            self.assertIsNone(C.quick_reply(q), q)


class CompareBot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "index.sqlite3")
        make_index(self.path)
        self.records = mock.patch.object(C, "week_records", lambda ws: 100 * len(ws))
        self.records.start()

    def tearDown(self):
        self.records.stop()
        C._vector_memo.clear()
        self.tmp.cleanup()

    def test_two_weeks_side_by_side_without_writing_model(self):
        luna = FakeLuna(chat_route=route(intent="compare_periods", period="latest_week"))
        bot = C.Chatbot("luna", luna=luna, embed=fake_embed, index_path=self.path, today=date(2026, 11, 26))
        o = bot.ask("So sánh tin kỳ này với kỳ trước")
        c = o["compare"]
        self.assertEqual(o["intent"], "compare_periods")
        self.assertEqual((c["a"]["weeks"], c["b"]["weeks"]), (["2026-11-09"], ["2026-11-16"]))
        self.assertEqual((c["a"]["matched"], c["b"]["matched"]), (1, 2))
        self.assertEqual({r["name"]: (r["a"], r["b"]) for r in c["by_country"]}, {"Hàn Quốc": (0, 1), "Nhật Bản": (1, 0), "Việt Nam": (0, 1)})
        self.assertEqual(len(c["new"]), 2)  # không tin nào ở kỳ B cùng sự kiện với tin kỳ A
        self.assertIn("tỷ trọng", c["note"])
        self.assertEqual(o["interpreted"]["period"], "tuần 16/11/2026 so với tuần 09/11/2026")
        self.assertEqual([x["stage"] for x in o["calls"]], ["chat_route"])  # chỉ router; số liệu tính bằng mã

    def test_country_filter_applies_to_both_periods(self):
        luna = FakeLuna(chat_route=route(intent="compare_periods", countries=["KR"]))
        bot = C.Chatbot("luna", luna=luna, embed=fake_embed, index_path=self.path, today=date(2026, 11, 26))
        c = bot.ask("So sánh tin về Hàn Quốc tuần 9/11 và tuần 16/11")["compare"]
        self.assertEqual((c["a"]["matched"], c["b"]["matched"]), (0, 1))

    def test_help_skips_the_router(self):
        luna = FakeLuna()
        o = C.Chatbot("luna", luna=luna, embed=fake_embed, index_path=self.path).ask("bạn có thể xuất file excel không")
        self.assertEqual(o["intent"], "help")
        self.assertNotIn("export", o)
        self.assertEqual(luna.calls, [])


class BackgroundIndex(unittest.TestCase):
    def test_changed_data_does_not_block_a_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "index.sqlite3")
            make_index(path)
            with mock.patch.object(C, "index_stamp", lambda: "new"), mock.patch.object(C, "build_index") as build, \
                    mock.patch.object(C.threading, "Thread") as thread:
                C._background["thread"] = None
                C.ensure_index(path, wait=False)
                build.assert_not_called()
                thread.assert_called_once()
                C.ensure_index(path, wait=True)
                build.assert_called_once()
            C._background["thread"] = None


class TwoLatestPeriods(unittest.TestCase):
    def test_two_latest_periods_are_one_week_each(self):
        r = dict(period="last_n_weeks", n_weeks=2)
        self.assertEqual(C.compare_spans(r, WEEKS, "Số tin hai kỳ gần nhất thay đổi thế nào?", date(2026, 12, 2)),
                         (["2026-11-16"], ["2026-11-23"]))


class IncompleteAnswer(unittest.TestCase):
    def test_truncated_answer_is_retried_then_reported_not_raised(self):
        from luna import ModelError

        class Flaky:
            def __init__(self, fail):
                self.fail, self.calls, self.tokens = fail, [], []

            def ask(self, stage, prompt, data, schema, max_output_tokens=800):
                self.tokens.append(max_output_tokens)
                if len(self.tokens) <= self.fail:
                    raise ModelError("Phản hồi chưa hoàn tất")
                return {"ok": True}
        bot = C.Chatbot("luna", luna=Flaky(1))
        self.assertEqual(bot._write("chat_answer", "p", {}, {}, 900), {"ok": True})
        self.assertEqual(bot._luna.tokens, [900, 1800])
        self.assertIsNone(C.Chatbot("luna", luna=Flaky(2))._write("chat_answer", "p", {}, {}, 900))


class Features(unittest.TestCase):
    """02/12/2026: bảng giá, dòng thời gian, giải thích xếp hạng (chỉ bằng mã trên dữ liệu đã kiểm chứng)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "index.sqlite3")
        make_index(self.path)

    def tearDown(self):
        C._vector_memo.clear()
        self.tmp.cleanup()

    def bot(self, luna):
        return C.Chatbot("luna", luna=luna, embed=fake_embed, index_path=self.path, today=date(2026, 11, 26))

    def test_price_question_adds_a_price_table_from_verified_text(self):
        def answer(data):
            sid = next(s["id"] for s in data["stories"] if "Sokcho" in s["title"])
            return dict(summary="Có giá ở Sokcho.", missing="", points=[dict(text="Sokcho thu 1,82 triệu won cho 2 tuần.", sources=[sid])])
        luna = FakeLuna(chat_route=route(query="giá trung tâm ở cữ", keywords=["trung tâm ở cữ"], countries=["KR"]),
                        chat_answer=answer, chat_verify=dict(verdicts=[dict(index=0, verdict="supported")]))
        o = self.bot(luna).ask("Giá gói trung tâm ở cữ công lập ở Hàn Quốc?")
        self.assertEqual(o["prices"][0]["amounts"], ["1,82 triệu won"])
        self.assertEqual(o["prices"][0]["duration"], "2 tuần")
        self.assertEqual(o["prices"][0]["n"], o["refs"][0]["n"])  # cùng số nguồn với câu trả lời
        plain = self.bot(FakeLuna(chat_route=route(query="dịch vụ tại nhà", countries=["JP"]), chat_answer=dict(
            summary="", missing="", points=[]), chat_verify=dict(verdicts=[]))).ask("Tin về dịch vụ tại nhà ở Nhật")
        self.assertNotIn("prices", plain)

    def test_timeline_orders_stories_by_day_without_writing_model(self):
        luna = FakeLuna(chat_route=route(intent="timeline", query="chăm sóc sau sinh"))
        o = self.bot(luna).ask("Diễn biến dịch vụ chăm sóc sau sinh qua các kỳ")
        days = [r["day"] for r in o["timeline"]["rows"]]
        self.assertEqual(days, sorted(days))
        self.assertEqual([c["stage"] for c in o["calls"]], ["chat_route"])

    def test_explain_rank_for_selected_story(self):
        luna = FakeLuna(chat_route=route(intent="item_question"))
        o = self.bot(luna).ask("Vì sao tin này xếp cao?", item_id="a" * 64)
        self.assertEqual(o["intent"], "explain_rank")
        self.assertTrue(o["answer"]["summary"].startswith("Tin đứng hạng 1/2"))
        self.assertEqual(o["refs"][0]["id"], "a" * 64)
        normal = self.bot(FakeLuna(chat_route=route(intent="item_question"), chat_item=dict(found=False, points=[], quotes=[])))
        self.assertEqual(normal.ask("Bài này nêu giá không?", item_id="a" * 64)["intent"], "item_question")

    def test_explain_rank_reads_scores(self):
        s = dict(id="s", week="2026-11-23", rank=2, check=[], evidence=dict(
            scores=dict(S=2.99, SJ=2.99, J3B=2.9), usefulness_confidence=1.0, news_event=0.98, scope_confinement=0.1,
            scope_postpartum=0.99, route_reason="Mức high", members=3))
        week = [dict(s, id="a", rank=1, evidence=dict(scores=dict(SJ=3.0))), s, dict(s, id="c", rank=3, evidence=dict(scores=dict(SJ=2.98)))]
        lines = C.explain_rank(s, week)
        self.assertIn("thuộc 5 tin đầu email", lines[0])
        self.assertTrue(any("Không bị trừ điểm" in x for x in lines))
        self.assertTrue(any("gộp từ 3 bài" in x for x in lines))
        self.assertTrue(any("gần như ngang nhau" in x for x in lines))


class FollowUps(unittest.TestCase):
    def test_this_period_wins_over_previous_in_one_question(self):
        r = C.tighten(route(intent="stats", period="all"), "Vì sao tin số 3 kỳ này xếp hạng cao so với kỳ trước?", ["KR"])
        self.assertNotEqual(r["period"], "previous_week")
        r = C.tighten(route(intent="stats", period="all"), "Kỳ trước có bao nhiêu tin?", ["KR"])
        self.assertEqual(r["period"], "previous_week")

    def test_item_question_after_explain_uses_that_item(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "index.sqlite3")
            make_index(path)
            luna = FakeLuna(chat_route=route(intent="item_question"), chat_item=dict(found=False, points=[], quotes=[]))
            bot = C.Chatbot("luna", luna=luna, embed=fake_embed, index_path=path, today=date(2026, 11, 26))
            o = bot.ask("Nội dung tin đó là gì?", history=[dict(question="Vì sao tin này xếp cao?", intent="explain_rank", item_id="a" * 64)])
            self.assertEqual(o["refs"][0]["id"], "a" * 64)
            C._vector_memo.clear()
