import unittest

import screen
import screen_luna as SL
from luna import ModelError


def answer(**over):
    """A complete Luna decision for the battery: everything 'no', scores 1/unsure, then overrides."""
    out = {"reason": "test", "scope_quote": ""}
    for name, q in screen.QUESTIONS.items():
        if q["type"] == "noul":
            out[name] = "no"
        else:
            out[name], out[name + "_sure"] = 1, "unsure"
    out.update(over)
    return out


class FakeLuna:
    def __init__(self, decision):
        self.decision, self.calls, self.seen = decision, [], []

    def ask(self, stage, prompt, data, schema):
        self.seen.append((stage, prompt, data, schema))
        return self.decision


class Rubric(unittest.TestCase):
    def test_every_question_and_its_criteria_reach_the_prompt(self):
        text = SL.rubric(screen.QUESTIONS)
        for name, q in screen.QUESTIONS.items():
            self.assertIn(f"- {name} (", text)
            self.assertIn(q["instructions"], text)
        self.assertIn(screen.SCOPE["scope_confinement"]["criteria"]["true"], text)
        self.assertIn("3 = " + screen.RANK["usefulness"]["criteria"][3], text)

    def test_schema_orders_reason_and_quote_first_and_uses_enums(self):
        schema = SL.output_schema(screen.QUESTIONS, screening=True)
        self.assertEqual(schema["required"][:2], ["reason", "scope_quote"])
        self.assertEqual(schema["properties"]["only_pregnancy"]["enum"], ["yes", "unclear", "no"])
        self.assertEqual(schema["properties"]["usefulness"]["enum"], [0, 1, 2, 3])
        self.assertIn("usefulness_sure", schema["required"])
        self.assertFalse(schema["additionalProperties"])
        self.assertNotIn("scope_quote", SL.output_schema({"conflict": screen.noul("x?")}, screening=False)["properties"])


class Mapping(unittest.TestCase):
    state = {"kind": "article", "content": "Trung tâm ở cữ mới mở tại Quận 7, gói 28 ngày giá 120 triệu đồng."}

    def judge(self, **over):
        fake = FakeLuna(answer(**over))
        return SL.LunaJudge(fake).call("screen", self.state, screen.QUESTIONS), fake

    def test_grounded_yes_becomes_a_clear_keep(self):
        raw, fake = self.judge(scope_confinement="yes", scope_quote="Trung tâm ở cữ mới mở tại Quận 7",
                               usefulness=3, usefulness_sure="sure", dim_services="yes")
        a = screen.parse(raw)
        self.assertEqual(a["scope_confinement"], 0.9)
        self.assertEqual(a["usefulness"]["score"], 3.0)
        self.assertGreaterEqual(a["usefulness"]["confidence"], 0.5)
        self.assertEqual(screen.dimension(a), "services")
        self.assertEqual(screen.route(dict(relevance_hint="medium"), dict(evidence="excerpt", answers=a, error=None))[0], "keep")
        self.assertTrue(fake.seen[0][1].startswith(SL.SCREEN_PROMPT))

    def test_g2_yes_without_a_verbatim_quote_goes_to_the_second_opinion(self):
        raw, _ = self.judge(scope_confinement="yes", scope_quote="a confinement centre opened")
        a = screen.parse(raw)
        self.assertEqual(a["scope_confinement"], 0.5)
        route = screen.route(dict(relevance_hint="medium"), dict(evidence="excerpt", answers=a, error=None))[0]
        self.assertEqual(route, "luna")

    def test_g3_scope_and_only_pregnancy_both_yes_is_contradictory(self):
        raw, _ = self.judge(scope_postpartum="yes", only_pregnancy="yes", scope_quote="gói 28 ngày")
        a = screen.parse(raw)
        self.assertEqual((a["scope_postpartum"], a["only_pregnancy"]), (0.5, 0.5))

    def test_exclusion_yes_drops_a_medium_item(self):
        raw, _ = self.judge(scope_postpartum="yes", scope_quote="gói 28 ngày", financial_filing="yes")
        a = screen.parse(raw)
        self.assertEqual(screen.route(dict(relevance_hint="medium"), dict(evidence="excerpt", answers=a, error=None))[0], "drop")

    def test_invalid_values_raise_so_the_pipeline_fallback_applies(self):
        with self.assertRaises(ModelError):
            self.judge(usefulness=7)
        with self.assertRaises(ModelError):
            self.judge(sales_pitch="maybe")

    def test_generic_questions_use_the_generic_prompt(self):
        fake = FakeLuna({"reason": "x", "conflict": "yes"})
        question = {"conflict": screen.noul("Do `source_a` and `source_b` state different values?")}
        raw = SL.LunaJudge(fake).call("conflict", {"source_a": "a", "source_b": "b"}, question)
        self.assertEqual(raw["conflict"], {"type": "noul", "noul": 0.9})
        self.assertTrue(fake.seen[0][1].startswith(SL.GENERIC_PROMPT))

    def test_version_and_cache_follow_the_sampling_setting(self):
        self.assertNotEqual(SL.cache_path(0), SL.cache_path(None))
        self.assertIn(SL.PROMPT_VERSION, SL.LunaJudge(FakeLuna({}), 0).model)


class Rerank(unittest.TestCase):
    def test_returns_every_id_once_whatever_the_model_answers(self):
        items = [dict(id=f"id{i}", text=f"tin {i}") for i in range(5)]
        fake = FakeLuna({"order": ["id3", "id3", "zzz", "id1"]})
        order = SL.rerank(fake, items, seed=1)
        self.assertEqual(order[:2], ["id3", "id1"])
        self.assertEqual(sorted(order), [f"id{i}" for i in range(5)])
        stage, prompt, data, schema = fake.seen[0]
        self.assertEqual(stage, "rerank")
        self.assertEqual(sorted(schema["properties"]["order"]["items"]["enum"]), [f"id{i}" for i in range(5)])
        self.assertIn(screen.RANK["usefulness"]["criteria"][3], prompt)

    def test_input_is_shuffled_deterministically(self):
        items = [dict(id=f"id{i}", text="") for i in range(8)]
        first, second = FakeLuna({"order": []}), FakeLuna({"order": []})
        SL.rerank(first, items, seed=20261102)
        SL.rerank(second, items, seed=20261102)
        self.assertEqual(first.seen[0][2], second.seen[0][2])
        self.assertNotEqual([i["id"] for i in first.seen[0][2]["items"]], [i["id"] for i in items])


if __name__ == "__main__":
    unittest.main()
