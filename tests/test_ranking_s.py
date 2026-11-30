"""Formula S + SG gate + J3b gate (ranking_s.py, official from 25/11/2026). No model is called."""
import unittest

import ranking_s as R


def story(i, p3=1.0, j3b=3.0, flags=(), title="", summary="", kind="article", evidence="excerpt", independent=1):
    s = dict(item_id=i, answers=dict(usefulness=dict(score=3, confidence=0.9, p={3: p3, 1: 1 - p3})), j3b=j3b,
             flags_jev=list(flags), title=title, summary=summary, lead=dict(kind=kind), evidence=evidence,
             independent=independent)
    s["scores"] = R.scores(s)
    return s


class Scores(unittest.TestCase):
    def test_s_is_expected_usefulness_minus_flag(self):
        self.assertAlmostEqual(story("a", p3=0.9)["scores"]["S"], 0.9 * 3 + 0.1 * 1)
        self.assertAlmostEqual(story("b", flags=["undisclosed_ad"])["scores"]["S"], 3 - 0.3)

    def test_j3b_gate_only_below_the_threshold(self):
        self.assertEqual(story("a", j3b=1.6)["scores"]["SJ"], story("a", j3b=1.6)["scores"]["S"])
        self.assertAlmostEqual(story("b", j3b=1.4)["scores"]["SJ"], 3 - 1.0)
        self.assertEqual(story("c", j3b=None)["scores"]["SJ"], 3)  # no J3b answer: no gate
        self.assertAlmostEqual(story("d", j3b=2.2)["scores"]["J3B"], 2.2)

    def test_no_answers_means_no_score(self):
        self.assertIsNone(R.scores(dict(item_id="x", answers=None)))

    def test_ties_go_to_more_sources_then_newer(self):
        a, b, c = story("a"), story("b", independent=2), story("c")
        order = [s["item_id"] for s in R.order([a, b, c], "SJ", {"a": 0.2, "c": 0.9})]
        self.assertEqual(order, ["b", "c", "a"])

    def test_sjf_breaks_same_day_ties_by_publication_time_and_falls_back_to_first_seen(self):
        older, newest, most_sources, unknown = [story(i) for i in ("a", "b", "c", "d")]
        older["lead"]["published_at"] = "2026-11-23T16:00:00+07:00"
        newest["lead"]["published_at"] = "2026-11-23T10:00:00Z"
        most_sources["independent"] = 2
        most_sources["lead"]["first_seen_at"] = "2026-11-22"
        order = R.order([older, unknown, newest, most_sources], "SJ")
        self.assertEqual([s["item_id"] for s in order], ["c", "b", "a", "d"])


class Gate(unittest.TestCase):
    def test_rule_score_reads_the_vietnamese_text(self):
        self.assertGreater(R.rule_score(story("a", title="Seoul mở trung tâm ở cữ công lập", summary="Phí 2 tuần 2 triệu won")), 0)
        self.assertLess(R.rule_score(story("b", title="Nghiên cứu về trầm cảm sau sinh", kind="research")), 0)
        self.assertLess(R.rule_score(story("c", title="Lời chúc hậu sản bình an", kind="comment")), 0)
        # a personal post about a service stays positive (service +2, customer +1 outweigh comment -1)
        self.assertGreater(R.rule_score(story("d", title="Trải nghiệm 10 ngày ở trung tâm ở cữ", kind="comment")), 0)

    def test_negative_stories_leave_the_email_top_only(self):
        by_id = {i: story(i, title="Trung tâm ở cữ mở thêm cơ sở") for i in "abcdefg"}
        by_id["b"].update(title="Nghiên cứu về băng huyết", lead=dict(kind="research"))
        self.assertEqual(R.gate(list("abcdefg"), by_id), list("acdefbg"))
        self.assertEqual(R.gate(list("acdefgb"), by_id), list("acdefgb"))  # below the top: untouched


class ShadowScore(unittest.TestCase):
    def test_shadow_scores_the_source_with_the_period_and_penalty(self):
        calls = []

        class Judge:
            model = "test-jev"

            def call(self, stage, state, questions):
                calls.append((stage, state))
                return {"market_impact": {"type": "score", "score": 3.0, "confidence": 0.9,
                                          "probabilities": {"2": 0.25, "3": 0.75}}}

        item = story("a", flags=["undisclosed_ad"])
        item["lead"] = dict(kind="article", title="Dịch vụ mới", published_at="2026-11-18")
        self.assertAlmostEqual(R.shadow_score(Judge(), item, R.screen.Cache(None), "2026-11-16", "2026-11-23"), 2.45)
        self.assertEqual(calls, [("rank_j4", {"kind": "article", "content": "Dịch vụ mới",
                                           "published_at": "2026-11-18", "window_from": "2026-11-16",
                                           "window_until": "2026-11-23"})])

    def test_shadow_keeps_missing_answers_unscored(self):
        item = story("a")
        item["lead"] = dict(kind="comment", title="Public post", group=["social_community"])
        self.assertIsNone(R.shadow_score(object(), item, R.screen.Cache(None), "2026-11-16", "2026-11-23"))

    def test_shadow_does_not_cache_malformed_probabilities(self):
        from luna import ModelError

        class Judge:
            model = "test-jev"

            def call(self, stage, state, questions):
                return {"market_impact": {"type": "score", "score": 3, "confidence": 0.9,
                                          "probabilities": {"high": 0.9}}}

        item = story("a")
        item["lead"] = dict(kind="article", title="Dịch vụ mới")
        cache = R.screen.Cache(None)
        with self.assertRaises(ModelError):
            R.shadow_score(Judge(), item, cache, "2026-11-16", "2026-11-23")
        self.assertFalse(cache.rows)


if __name__ == "__main__":
    unittest.main()
