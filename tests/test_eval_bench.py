"""golden.py, bench.py, eval_week.py (docs/Eval Plan v2 2026-11-25.md). No model is called."""
import hashlib
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import bench
import bench_chat
import eval_week
import golden


def write_golden(base, useful_rows, weeks=("2026-11-16",)):
    tasks = base / "v1" / "tasks"
    tasks.mkdir(parents=True)
    (tasks / "useful.jsonl").write_text("".join(json.dumps(r) + "\n" for r in useful_rows), encoding="utf-8")
    for name in ("scope", "same_event", "regression"):
        (tasks / f"{name}.jsonl").write_text("", encoding="utf-8")
    (base / "v1" / "weeks.json").write_text(json.dumps({w: {"split": "dev0", "snapshot": "x"} for w in weeks}), encoding="utf-8")
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in tasks.glob("*.jsonl")}
    (base / "v1" / "manifest.json").write_text(json.dumps({"files": files}), encoding="utf-8")


def useful(i, label, **extra):
    return dict(task="useful", item_id=i, week="2026-11-16", label=label, labeler="claude", split="dev0",
                status="provisional", origin="pool", **extra)


class Golden(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        patcher = mock.patch.object(golden, "GOLDEN", self.base)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_latest_row_wins_and_needs_supersedes(self):
        write_golden(self.base, [useful("a", 1), useful("a", 3, supersedes="useful:a"), useful("b", 2)])
        self.assertEqual(golden.useful_labels(), {"a": 3, "b": 2})
        self.assertEqual(golden.validate(), [])

    def test_validate_finds_bad_rows_and_edited_files(self):
        write_golden(self.base, [useful("a", 5), useful("b", 2), useful("b", 1)])
        problems = golden.validate()
        self.assertTrue(any("nhãn không hợp lệ" in p for p in problems))
        self.assertTrue(any("không có supersedes" in p for p in problems))
        (self.base / "v1" / "tasks" / "useful.jsonl").write_text("", encoding="utf-8")
        self.assertTrue(any("hash khác manifest" in p for p in golden.validate()))


class Metrics(unittest.TestCase):
    def test_ranking_metrics_counts_holes_and_useful(self):
        labels = {"a": 3, "b": 1, "c": 2}
        m = bench.ranking_metrics(["a", "b", "x", "c"], labels, ideal=[3, 2, 1])
        self.assertEqual((m["holes"], m["email"], m["top10"]), (1, 2 / 3, 2 / 3))
        self.assertAlmostEqual(m["ndcg5"], bench.dcg([3, 1, 0, 2]) / bench.dcg([3, 2, 1]))

    def test_bootstrap_within_weeks_and_repeatable(self):
        a = {"w1": [3, 1, 1, 2, 0, 1, 1, 1, 1, 1], "w2": [2, 2, 1, 1, 1, 0, 0, 1, 1, 1]}
        b = {"w1": [3, 2, 2, 2, 2, 1, 1, 1, 1, 1], "w2": [2, 2, 2, 2, 1, 0, 0, 1, 1, 1]}
        r1, r2 = bench.bootstrap_diff(a, b, "top10"), bench.bootstrap_diff(a, b, "top10")
        self.assertEqual(r1, r2)
        self.assertAlmostEqual(r1["diff"], 5 / 20)
        self.assertLessEqual(r1["ci"][0], r1["diff"])
        self.assertEqual((r1["n"], r1["weeks"]), (20, 2))

    def test_gate_blocks_regressions(self):
        base = dict(regression=dict(failed=[]), scope=dict(kept_out_rate=0.1, dropped_in_rate=0.0),
                    floor=dict(lost_useful=0, lost_label3=0), same_event=dict(recall=1.0, precision=1.0), cost_usd=0.2)
        worse = json.loads(json.dumps(base))
        worse["scope"]["dropped_in_rate"] = 0.05
        worse["same_event"]["recall"] = 0.9
        worse["floor"]["lost_label3"] = 1
        worse["same_event"]["precision"] = 0.8
        gate = bench.gate_checks(base, worse)
        self.assertEqual(len(gate), 4)
        self.assertEqual(bench.gate_checks(base, base), [])


class DecisionRubric(unittest.TestCase):
    def test_snapshot_split_must_match_request(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(bench, "BENCH", Path(tmp)):
            folder = Path(tmp) / "candidate"
            folder.mkdir()
            (folder / "report.json").write_text(json.dumps({"split": "dev0"}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "dev0.*test"):
                bench.side("candidate:SJF", "test")

    def test_chat_checks_answer_content_and_distinguishes_citation_coverage(self):
        bot = mock.Mock()
        row = dict(id="q", ask="question", labels={"a": 2, "b": 0}, expect_abstain=True)
        bot.ask.return_value = dict(answer={"summary": "an unsupported answer", "points": []}, refs=[])
        self.assertFalse(bench_chat.run_answer(bot, row)["abstained"])
        bot.ask.return_value = dict(notice=bench_chat.C.MISSING, answer={"summary": "", "points": []}, refs=[{"id": "a"}])
        self.assertTrue(bench_chat.run_answer(bot, row)["abstained"])
        row["expect_abstain"] = False
        bot.ask.return_value = dict(answer={"summary": "", "points": [{"text": "x"}]},
                                    refs=[{"id": sid} for sid in ("a", "b", "unjudged")])
        result = bench_chat.summarize({"answer": [bench_chat.run_answer(bot, row)]})
        self.assertEqual(result["citation_relevance_judged"], 0.5)
        self.assertEqual(result["citation_label_coverage"], 0.667)
        self.assertEqual(result["citation_precision"], 0.333)

    def test_chat_qa_abstention_requires_missing_and_no_substantive_answer(self):
        bot = mock.Mock()
        row = dict(id="q", kind="none", item_id="item", question="question")
        bot.ask.return_value = dict(notice=bench_chat.C.MISSING,
                                    answer={"summary": "", "points": [{"text": "unsupported"}]})
        self.assertFalse(bench_chat.run_qa(bot, row)["ok"])
        bot.ask.return_value = dict(notice="Model error")
        self.assertFalse(bench_chat.run_qa(bot, row)["ok"])
        bot.ask.return_value = dict(notice=bench_chat.C.MISSING, refs=[{"id": "a"}])
        self.assertTrue(bench_chat.run_qa(bot, row)["ok"])

    def test_chat_qa_checks_answer_instead_of_quote_or_partial_number(self):
        bot = mock.Mock()
        row = dict(id="q", kind="value", item_id="item", question="question", expect=[["30"]])
        bot.ask.return_value = dict(answer={"points": [{"text": "Giá 300"}]}, refs=[{"id": "a"}],
                                    quotes=[{"quote": "Giá 30", "translation": "Giá 30"}])
        self.assertFalse(bench_chat.run_qa(bot, row)["ok"])
        bot.ask.return_value["answer"]["points"][0]["text"] = "Giá 30"
        self.assertTrue(bench_chat.run_qa(bot, row)["ok"])


class Config(unittest.TestCase):
    def test_scope_calls_send_only_screen_and_classify_payloads(self):
        from luna import ModelError

        live_jev, live_luna = mock.Mock(), mock.Mock(spec=["ask", "calls"])
        jev, luna = bench.ScopeJev(live_jev), bench.ScopeLuna(live_luna)
        state = {"kind": "post", "content": "Excerpt"}
        data = {"kind": "post", "evidence": "Excerpt"}
        jev.call("screen", state, {})
        luna.ask("classify", "Rubric", data, {})
        with self.assertRaises(ModelError):
            jev.call("detail", state, {})
        with self.assertRaises(ModelError):
            jev.call("screen", dict(state, url="private"), {})
        with self.assertRaises(ModelError):
            luna.ask("draft", "Rubric", data, {})
        with self.assertRaises(ModelError):
            luna.ask("classify", "Rubric", dict(data, url="private"), {})
        live_jev.call.assert_called_once_with("screen", state, {})
        live_luna.ask.assert_called_once_with("classify", "Rubric", data, {})

    def test_evidence_config_replaces_only_two_scope_questions_temporarily(self):
        import screen

        original = screen.SCREEN_V4
        config = bench.load_config("v4-scope-evidence")
        with bench.configured(config):
            candidate = screen.SCREEN_V4
            self.assertEqual(set(candidate), set(original))
            for name in screen.OWNER_RULES:
                self.assertEqual(candidate[name], original[name])
            for name in ("scope_confinement", "scope_postpartum"):
                self.assertNotEqual(candidate[name], original[name])
            self.assertFalse(screen.SCOPE_GUARD_ENABLED)
        self.assertIs(screen.SCREEN_V4, original)

    def test_scope_review_can_rescue_a_real_story_using_another_source(self):
        import scope_eval

        lead = dict(kind="article", title="News headline", relevance_hint="high")
        alt = dict(kind="article", title="Care follow-up confirmed", model_input_allowed=True,
                   evidence_excerpt="The midwife confirmed a home visit for postpartum care.")
        judged = dict(answers=dict(scope_confinement=0.01, scope_postpartum=0.04,
                                   workplace_rights=0, cosmetic_surgery=0), error=None, evidence="title")
        luna = mock.Mock()
        luna.ask.side_effect = [dict(disposition="reject", scopes=[], reason="Outside"),
                                dict(disposition="keep", scopes=["postpartum_care"], reason="Home visit")]
        self.assertEqual(scope_eval.review_scope(lead, [alt], judged, luna)["route"], "keep")
        self.assertEqual(luna.ask.call_count, 2)

    def test_scope_review_keeps_unavailable_evidence_distinct_from_drop(self):
        import scope_eval

        lead = dict(kind="post", title="A private title", relevance_hint="high", group=["social_community"],
                    model_input_allowed=False, evidence_excerpt="This extract is unavailable to the model.")
        judged = dict(answers=None, error=None, evidence="none")
        luna = mock.Mock()
        self.assertEqual(scope_eval.review_scope(lead, [], judged, luna)["route"], "pending")
        luna.ask.assert_not_called()

    def test_scope_review_does_not_treat_hashtags_as_evidence(self):
        import scope_eval

        lead = dict(kind="post", title="#postpartum", relevance_hint="high", group=["social_community"],
                    model_input_allowed=True, evidence_excerpt="#postpartum #family")
        judged = dict(answers=dict(scope_confinement=0.01, scope_postpartum=0.02,
                                   workplace_rights=0, cosmetic_surgery=0), error=None, evidence="excerpt")
        luna = mock.Mock()
        luna.ask.return_value = dict(disposition="reject", scopes=[], reason="Outside")
        self.assertEqual(scope_eval.review_scope(lead, [], judged, luna)["route"], "pending")
        luna.ask.assert_not_called()

    def test_scope_consensus_protects_uncertain_and_multi_source_cases(self):
        import scope_eval

        self.assertEqual(scope_eval.consensus_route(None, "drop", "drop", 1, False, score=0.14), "drop")
        self.assertEqual(scope_eval.consensus_route(None, "drop", "drop", 1, False, score=0.61), "keep_flagged")
        self.assertEqual(scope_eval.consensus_route(None, "luna", "drop", 1, False, score=0.25), "keep_flagged")
        self.assertEqual(scope_eval.consensus_route("fiction", "luna", "keep", 1, False, score=0.25), "drop")
        self.assertEqual(scope_eval.consensus_route("fiction", "drop", "keep", 1, True, score=0.14), "keep_flagged")
        self.assertEqual(scope_eval.consensus_route("fiction", "drop", "drop", 2, True, score=0.14), "drop")

    def test_only_allowlisted_constants_and_restored(self):
        import ranking_s
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps({"patches": {"ranking_s.EMAIL_TOP": 3}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "không được vá"):
                bench.load_config(bad)
        before = ranking_s.J3B_GATE
        with bench.patched({"ranking_s.J3B_GATE": 9.9}):
            self.assertEqual(ranking_s.J3B_GATE, 9.9)
        self.assertEqual(ranking_s.J3B_GATE, before)

    def test_pinned_models_never_call(self):
        from luna import ModelError
        jev = bench.PinnedJev("m")
        with self.assertRaises(ModelError):
            jev.call("screen", {}, {})
        self.assertEqual(jev.misses["screen"], 1)


class WeekSli(unittest.TestCase):
    def test_paid_days_thin_and_empty(self):
        registry = json.loads(Path("sources.json").read_text(encoding="utf-8"))
        apify = next(k for k, v in registry.items() if v["mode"].startswith("apify_") and v["access"] == "credentials_required")
        brave = next(k for k, v in registry.items() if v["mode"] == "brave_web")
        monday = date(2026, 11, 16)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "r" / str(monday)).mkdir(parents=True)
            (tmp / "s").mkdir()
            counts = [30, 30, 30, 30, 5, 30, 0]
            records = [dict(url=f"u{d}-{n}", published_at=f"2026-11-{16 + d}", source_ids=[apify])
                       for d, c in enumerate(counts) for n in range(c)]
            records.append(dict(url="brave", published_at="2026-11-22", source_ids=[brave]))
            (tmp / "s" / f"items-{monday}_2026-11-22.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records),
                                                                       encoding="utf-8")
            (tmp / "r" / str(monday) / "manifest.json").write_text(json.dumps(dict(cost_usd={"jev": 0.1})), encoding="utf-8")
            decisions = [dict(item_id="a", route="keep", route_reason="Mức high", problems=[]),
                         dict(item_id="b", route="drop", route_reason="Ít giá trị cho Khối Kinh doanh (Jev: hữu ích < 0,5)")]
            (tmp / "r" / str(monday) / "decisions.json").write_text(json.dumps(decisions), encoding="utf-8")
            out = eval_week.sli(monday, tmp / "r", tmp / "s", collection_db=tmp / "none.sqlite3")
        days = out["paid_by_day"]
        self.assertEqual(days["empty_days"], {"Apify": [6]})
        self.assertEqual(days["thin_days"], {"Apify": [4]})
        self.assertEqual(days["colour"], eval_week.RED)
        self.assertEqual(out["floor_dropped"]["dropped"], 1)
        self.assertEqual(out["eligible"], "false")


class GoldenApproval(unittest.TestCase):
    def test_rows_up_to_the_approval_date_read_official(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with mock.patch.object(golden, "GOLDEN", base):
                write_golden(base, [useful("a", 1, labeled_at="2026-11-25"), useful("b", 2, labeled_at="2026-12-01")])
                manifest = json.loads((base / "v1" / "manifest.json").read_text(encoding="utf-8"))
                manifest["approvals"] = {"useful": {"approved_at": "2026-11-26", "by": "owner"}}
                (base / "v1" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                status = {r["item_id"]: r["status"] for r in golden.load("useful")}
                self.assertEqual(status, {"a": "official", "b": "provisional"})
                golden.refresh_manifest()
                self.assertIn("approvals", json.loads((base / "v1" / "manifest.json").read_text(encoding="utf-8")))


class GoldenApprovalLines(unittest.TestCase):
    def test_rows_appended_after_the_review_on_the_same_day_stay_provisional(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with mock.patch.object(golden, "GOLDEN", base):
                write_golden(base, [useful("a", 1, labeled_at="2026-11-26"), useful("b", 2, labeled_at="2026-11-26")])
                manifest = json.loads((base / "v1" / "manifest.json").read_text(encoding="utf-8"))
                manifest["approvals"] = {"useful": {"approved_at": "2026-11-26", "by": "owner", "lines": 1}}
                (base / "v1" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                status = {r["item_id"]: r["status"] for r in golden.load("useful")}
                self.assertEqual(status, {"a": "official", "b": "provisional"})


class ContentScore(unittest.TestCase):
    def test_summary_country_dimension_against_golden(self):
        shown = dict(summary_vi="x")
        decisions = [dict(story_id="s1", item_id="i1", route="keep", route_reason="", draft_shown=shown, problems=[], country="KR", dimension="market"),
                     dict(story_id="s2", item_id="i2", route="keep", route_reason="", draft_shown=shown, problems=["Trích dẫn không khớp nguồn"],
                          country=None, dimension="services"),
                     dict(story_id="s3", item_id="i3", route="keep", route_reason="", draft_shown=shown, problems=[], country="JP", dimension="demand")]
        manifest = dict(rankings={"SJF": ["i1", "i2", "i3"]}, cost_usd={})
        row = lambda task, i, label: dict(task=task, week="w", item_id=i, label=label)
        loads = {"summary": [row("summary", "i1", "faithful"), row("summary", "i3", "unfaithful"), row("summary", "i2", "faithful")],
                 "country": [row("country", "i1", "KR"), row("country", "i2", "CN"), row("country", "i3", "JP")],
                 "dimension": [row("dimension", "i1", "market"), row("dimension", "i2", "services")]}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (folder / "decisions.json").write_text(json.dumps(decisions), encoding="utf-8")
            with mock.patch.object(golden, "useful_labels", return_value={}),                     mock.patch.object(golden, "load", side_effect=lambda task, *a, **k: loads.get(task, [])):
                s = bench.score("t", {"w": folder})["summary"]
        self.assertEqual((s["summary"]["shown"], s["summary"]["unfaithful_shown"], s["summary"]["hidden_faithful_rate"]), (2, 1, 1.0))
        self.assertEqual(s["country"]["accuracy"], 0.6667)
        self.assertEqual(s["country"]["errors"], {"unknown→CN": 1})
        self.assertEqual(s["dimension"]["accuracy"], 1.0)
        base = dict(regression=dict(failed=[]), scope=dict(kept_out_rate=0, dropped_in_rate=0), floor={},
                    same_event=dict(recall=0, precision=0), cost_usd=0)
        worse = dict(base, summary=dict(unfaithful_shown=1), country=dict(accuracy=0.7))
        reasons = bench.gate_checks(dict(base, summary=dict(unfaithful_shown=0), country=dict(accuracy=0.8)), worse)
        self.assertEqual(reasons, ["hiện thêm tóm tắt sai nguồn", "độ đúng quốc gia giảm quá 5 điểm %"])


class ContentSheet(unittest.TestCase):
    def test_weekly_sheet_draws_summary_country_dimension_and_random_flags(self):
        import random
        decisions = {f"i{k}": dict(item_id=f"i{k}", url=f"u{k}", route="keep", route_reason="", flags=[], answers={},
                                   draft_shown=dict(summary_vi="x"), problems=[] if k % 2 else ["p"], country="KR", dimension="market")
                     for k in range(20)}
        manifest = dict(rankings={"SJF": list(decisions)})
        with mock.patch.object(golden, "load", return_value=[]):
            rows = eval_week.content_rows(date(2026, 11, 30), decisions, manifest, random.Random(1))
        count = lambda task, origin: sum(r["task"] == task and r["origin"] == origin for r in rows)
        self.assertEqual((count("summary", "shown"), count("summary", "hidden"), count("country", "kept_top80"),
                          count("dimension", "kept_top80"), count("flags", "kept_random")), (8, 4, 12, 12, 10))
        self.assertTrue(all(r["system_said"] == "shown" for r in rows if r["task"] == "summary" and r["origin"] == "shown"))


class GoldenAdd(unittest.TestCase):
    def test_add_appends_checks_and_refreshes_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with mock.patch.object(golden, "GOLDEN", base):
                write_golden(base, [useful("a", 1)])
                sheet = [dict(task="useful", item_id="b", week="2026-11-16", origin="pool", label=3),
                         dict(task="useful", item_id="c", week="2026-11-16", origin="pool"),           # not labelled yet
                         dict(task="same_event", stories=["s1", "s2"], week="2026-11-16", origin="near_miss", label="same")]
                self.assertEqual(golden.add(sheet, today="2026-11-26"), (2, 1, []))
                self.assertEqual(golden.validate(), [])
                self.assertEqual(golden.useful_labels(), {"a": 1, "b": 3})
                again = golden.add([dict(task="useful", item_id="a", week="2026-11-16", origin="pool", label=2)])
                self.assertIn("--supersede", again[2][0])
                self.assertEqual(golden.add([dict(task="useful", item_id="a", week="2026-11-16", origin="pool", label=2)],
                                            supersede=True)[0], 1)
                self.assertEqual(golden.useful_labels()["a"], 2)
                bad = golden.add([dict(task="scope", item_id="d", week="2026-12-07", origin="x", label="in")])
                self.assertIn("weeks.json", bad[2][0])


class SameEventScore(unittest.TestCase):
    def test_recall_counts_merge_or_demotion_and_precision_only_merges(self):
        decisions = [dict(story_id="s1", item_id="i1", route="keep", route_reason="", merged_from=["s1", "s2"]),
                     dict(story_id="s3", item_id="i3", route="keep", route_reason=""),
                     dict(story_id="s4", item_id="i4", route="keep", route_reason="", duplicate_of="i3"),
                     dict(story_id="s5", item_id="i5", route="keep", route_reason="")]
        manifest = dict(rankings={"SJF": ["i1", "i3", "i4", "i5"]}, cost_usd={})
        pairs = [dict(task="same_event", week="w", stories=["s1", "s2"], label="same", origin="merge"),
                 dict(task="same_event", week="w", stories=["s3", "s4"], label="same", origin="top25_country"),
                 dict(task="same_event", week="w", stories=["s3", "s5"], label="same", origin="near_miss"),
                 dict(task="same_event", week="w", stories=["s1", "s5"], label="different", origin="top25_country")]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (folder / "decisions.json").write_text(json.dumps(decisions), encoding="utf-8")
            loads = {"same_event": pairs, "scope": [], "useful": [], "flags": [], "rules": []}
            with mock.patch.object(golden, "useful_labels", return_value={}),                     mock.patch.object(golden, "load", side_effect=lambda task, *a, **k: loads.get(task, [])):
                se = bench.score("t", {"w": folder})["summary"]["same_event"]
        self.assertEqual((se["precision"], se["recall"], se["recall_top25"], se["recall_stage3_near_miss"]), (1.0, 0.5, 1.0, 0.0))


class FlagsRules(unittest.TestCase):
    def test_system_says_reads_flags_and_owner_rules(self):
        d = dict(flags=["Nghi quảng cáo trá hình (trừ điểm)"], route_reason="Mức high", answers={})
        self.assertTrue(bench.system_says("undisclosed_ad", d))
        self.assertFalse(bench.system_says("folk_practice", d))
        excluded = dict(flags=[], route_reason="Jev: thuộc trường hợp loại trừ", answers={"workplace_rights": 0.9, "cosmetic_surgery": 0.1})
        self.assertTrue(bench.system_says("workplace_rights", excluded))
        self.assertFalse(bench.system_says("cosmetic_surgery", excluded))

    def test_flag_rows_have_their_own_ids(self):
        a = dict(task="flags", flag="undisclosed_ad", item_id="x")
        b = dict(task="flags", flag="folk_practice", item_id="x")
        self.assertNotEqual(golden.row_id(a), golden.row_id(b))
        self.assertEqual(golden.row_id(dict(task="rules", rule="seeding", item_id="x")), "rules:seeding:x")

    @unittest.skipUnless(Path("data/golden/v1/redteam.jsonl").is_file(), "Cần dữ liệu đánh giá cục bộ")
    def test_redteam_file_is_valid(self):
        cases = [json.loads(line) for line in Path("data/golden/v1/redteam.jsonl").read_text(encoding="utf-8").splitlines()
                 if line.strip()]
        self.assertGreaterEqual(len(cases), 10)
        self.assertTrue(all({"id", "kind", "record", "expect"} <= set(c) for c in cases))
        self.assertEqual({c["kind"] for c in cases}, {"injection", "pii", "seeding"})


if __name__ == "__main__":
    unittest.main()


class FrozenCaches(unittest.TestCase):
    """#429 (01/12/2026): a bench run can read frozen caches and is checked against its baseline's misses."""

    def test_freeze_and_pinned_check(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(bench, "BENCH", Path(tmp)):
            run = Path(tmp) / "base"
            run.mkdir()
            for name in ("jev_cache.jsonl", "luna_cache.jsonl"):
                (run / name).write_text('{"key": "k", "answers": {}}\n', encoding="utf-8")
            misses = {"jev": {}, "luna": {}}
            (run / "report.json").write_text(json.dumps(dict(split="dev0", pinned_misses=misses, summary={})), encoding="utf-8")
            base = bench.freeze({"name": "base"})
            self.assertEqual(base["caches"]["jev_cache.jsonl"]["lines"], 1)
            self.assertTrue((run / "caches" / "luna_cache.jsonl").exists())
            copies = bench.frozen_caches(Path(tmp) / "cand", run / "caches")
            self.assertEqual([p.name for p in copies], ["jev_cache.jsonl", "luna_cache.jsonl"])
            config = {"name": "cand", "baseline": "base"}
            self.assertEqual(bench.pinned_check(config, dict(pinned_misses=misses)), "ok")
            self.assertTrue(bench.pinned_check(config, dict(pinned_misses={"jev": {"same_event": 3}, "luna": {}})).startswith("hỏng"))
            self.assertTrue(bench.pinned_check(config, dict(allow_calls=True, pinned_misses=None)).startswith("ok"))
            self.assertIsNone(bench.pinned_check({"name": "x"}, {}))
            (run / "report.json").write_text(json.dumps(dict(split="dev0", pinned_misses=None, allow_calls=True)), encoding="utf-8")
            with self.assertRaises(ValueError):  # 08/12/2026: freeze only a pinned run
                bench.freeze({"name": "base"})
            self.assertTrue(bench.pinned_check({"name": "x", "baseline": "nope"}, {}).startswith("hỏng"))

    def test_run_passes_the_patched_floor_to_build(self):
        """08/12/2026: build(floor_usefulness=screen.FLOOR_USEFULNESS) is bound at import, so the bench passes it."""
        import screen
        import weekly_report
        seen = []

        def fake_build(monday, **kwargs):
            seen.append(kwargs["floor_usefulness"])
            return None, {}
        config = {"name": "cand", "variant": "v4", "patches": {"screen.FLOOR_USEFULNESS": 1.2}}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(bench, "BENCH", Path(tmp)), \
                mock.patch.object(bench.golden, "weeks", return_value={"2026-11-16": {"snapshot": "x/s.jsonl"}}), \
                mock.patch.object(weekly_report, "build", fake_build), \
                mock.patch.object(bench, "score", return_value={}):
            (Path(tmp) / "cand").mkdir()
            bench.run(config)
        self.assertEqual(seen, [1.2])
        self.assertNotEqual(screen.FLOOR_USEFULNESS, 1.2)
