"""Variant v2 of the weekly report (docs/Jev Usage Review 2026-11-18.md): J1 verification cascade, J2 story merge,
J3 re-rank R5, J4 ad flag."""
import tempfile
import unittest
from pathlib import Path

import screen
import weekly_report as W
from luna import ModelError
from test_report_phase import FakeLuna


class ScriptedJev:
    """Answers by question name; `values` overrides the default 0.05 (scope 0.9, dim_services 0.9)."""
    model = "scripted-jev"

    def __init__(self, values=None, fail=()):
        self.values, self.fail, self.calls = dict(values or {}), set(fail), []

    def call(self, stage, state, questions):
        self.calls.append(dict(stage=stage, status="ok", estimated_usd=0.0))
        if stage in self.fail:
            raise ModelError("down")
        out = {}
        for name, q in questions.items():
            if q["type"] == "noul":
                value = self.values.get(name, 0.9 if name.startswith("scope") or name == "dim_services" else 0.05)
                if callable(value):
                    value = value(state)
                out[name] = {"type": "noul", "noul": value}
            else:
                out[name] = {"type": "score", "score": 2.0, "confidence": 0.9, "probabilities": {"2": 1.0}}
        return out


def context(summary="Trung tâm mở tại Hà Nội"):
    return dict(draft=dict(title_vi="Tiêu đề", summary_vi=summary, specifications="", feedback=""),
                evidence="A care centre opened in Hanoi.", others=[])


class Verification(unittest.TestCase):
    def test_cascade_accepts_rejects_and_hands_the_middle_to_luna(self):
        cache = screen.Cache(None)
        self.assertEqual(W.jev_verify(ScriptedJev(), context(), cache)[0], "accept")
        verdict, answers, problem = W.jev_verify(ScriptedJev({"unsupported": 0.92}), context("x"), cache)
        self.assertEqual(verdict, "reject")
        self.assertIn("nguồn không có", problem)
        self.assertEqual(W.jev_verify(ScriptedJev({"overclaim": 0.5}), context("y"), cache)[0], "unsure")
        self.assertEqual(W.jev_verify(ScriptedJev(fail={"verify"}), context("z"), cache)[0], "error")

    def test_write_story_uses_luna_only_when_jev_is_not_sure(self):
        record = dict(url="https://a.example/x", title="Care centre", kind="article", group=["search"],
                      evidence_excerpt="Gói 28 đêm giá 179 triệu đồng tại Hà Nội", model_input_allowed=True)
        story = dict(lead=record, members=[record])
        luna = FakeLuna()
        done = W.write_story(luna, story, jev=ScriptedJev(), cache=screen.Cache(None))
        self.assertEqual(done["verified_by"], "jev")
        self.assertNotIn("verify", [c["stage"] for c in luna.calls])
        luna = FakeLuna()
        done = W.write_story(luna, story, jev=ScriptedJev({"overclaim": 0.5}), cache=screen.Cache(None))
        self.assertEqual(done["verified_by"], "luna (unsure)")
        self.assertIn("verify", [c["stage"] for c in luna.calls])
        done = W.write_story(FakeLuna(), story, jev=ScriptedJev({"contradicts": 0.8}), cache=screen.Cache(None))
        self.assertEqual(done["summary"], W.MISSING)
        self.assertTrue(done["draft_shown"]["summary_vi"])


class Merge(unittest.TestCase):
    def story(self, i, text, day="2026-03-10"):
        record = dict(url=f"https://n{i}.example/a", title=text[:40], kind="article", language="en",
                      evidence_excerpt=text, model_input_allowed=True, published_at=day, group=["search"])
        return W._story(f"s{i}", [record])

    def test_same_event_merges_only_above_the_threshold(self):
        a = self.story(1, "Gwangju council member calls for a public postpartum care centre for 6495 births")
        b = self.story(2, "Gwangju has 6495 births and no public postpartum care centre, council member says")
        c = self.story(3, "Gwangju council member says the city has no public postpartum centre at all")
        jev = ScriptedJev({"same_event": lambda s: 0.95 if "calls for" in s["item_a"] + s["item_b"] and "6495 births and"
                           in s["item_a"] + s["item_b"] else 0.5})
        merged, merges = W.merge_same_event(jev, [a, b, c], screen.Cache(None))
        self.assertEqual(len(merged), 2)
        big = next(s for s in merged if s.get("merged_from"))
        self.assertEqual(big["merged_from"], ["s1", "s2"])
        self.assertEqual(big["independent"], 2)
        self.assertEqual(len(merges), 1)

    def test_other_languages_and_far_dates_are_not_candidates(self):
        a = self.story(1, "Gwangju council member calls for a public postpartum care centre")
        b = self.story(2, "Gwangju council member calls for a public postpartum care centre", day="2026-04-30")
        jev = ScriptedJev({"same_event": 0.99})
        merged, _ = W.merge_same_event(jev, [a, b], screen.Cache(None))
        self.assertEqual(len(merged), 2)
        self.assertEqual(jev.calls, [])


class RankAndFlags(unittest.TestCase):
    def test_rerank_top_orders_the_head_by_rr(self):
        def answers(act):
            return dict(act_now=act, customer_voice=0, mother_focus=1, evergreen=0)
        by_id = {"a": dict(answers=answers(0.1)), "b": dict(answers=answers(0.9)), "c": dict(answers=None),
                 "d": dict(answers=answers(0.5))}
        self.assertEqual(W.rerank_top(["a", "b", "c", "d"], by_id, top=3), ["b", "a", "c", "d"])

    def test_ad_flag_needs_gain(self):
        a = {name: 0.0 for name in screen.QUESTIONS_V2}
        a["undisclosed_ad"] = 0.9
        self.assertEqual(screen.flags_v2(a), [])
        a["promotes_for_gain"] = 0.8
        self.assertEqual(screen.flags_v2(a), ["undisclosed_ad"])


class BuildV2(unittest.TestCase):
    def test_v2_build_records_variant_ranking_and_verifier(self):
        from test_report_phase import WeeklyReport  # helpers only; imported here so its tests do not run twice
        helper = WeeklyReport("test_empty_week_still_has_an_email")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            monday = helper.snapshot(tmp, [helper.record(1), helper.record(2)])
            folder, manifest = W.build(monday, jev=ScriptedJev(), luna=FakeLuna(), out_dir=tmp / "out", snapshot_dir=tmp,
                                       blocklist=set(), history=set(), cache=screen.Cache(None), gated={},
                                       author_country=lambda record: None, variant="v2")
            self.assertEqual(manifest["variant"], "v2")
            self.assertEqual(manifest["official_ranking"], "R5")
            self.assertEqual(manifest["battery"], screen.BATTERY_V2)
            self.assertEqual(manifest["verified_by"], {"jev": 2})
            self.assertIn("R5", manifest["rankings"])


if __name__ == "__main__":
    unittest.main()
