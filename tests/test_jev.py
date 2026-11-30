import unittest
from unittest.mock import Mock

from luna import ModelError
from jev import Jev, RoutedProvider, PROFILES


class RoutingTests(unittest.TestCase):
    def test_a_b_c_d_select_expected_stages(self):
        for profile, stages in PROFILES.items():
            with self.subTest(profile=profile):
                writer, jev = Mock(calls=[], max_calls=20), Mock(calls=[], max_calls=20)
                routed = RoutedProvider(writer, jev, profile, 20)
                for stage in ("classify", "draft", "verify"):
                    routed.ask(stage, "rubric", {}, {})
                self.assertEqual([x.args[0] for x in jev.ask.call_args_list], list(stages))
                self.assertIn("draft", [x.args[0] for x in writer.ask.call_args_list])

    def test_fallback_preserves_failed_attempt_and_records_reason(self):
        writer = Mock(calls=[], max_calls=20)
        jev = Mock(calls=[], max_calls=20)

        def fail(*args):
            jev.calls.append({"provider": "typesafe", "status": "error"})
            raise ModelError("HTTP 429")

        jev.ask.side_effect = fail
        routed = RoutedProvider(writer, jev, "jev", 20)
        routed.ask("classify", "rubric", {}, {})
        writer.ask.assert_called_once()
        self.assertEqual(routed.fallbacks[0]["stage"], "classify")
        self.assertEqual(len(routed.calls), 1)

    def test_budget_applies_across_both_providers(self):
        writer, jev = Mock(calls=[{}], max_calls=20), Mock(calls=[{}], max_calls=20)
        routed = RoutedProvider(writer, jev, "jev", 2)
        routed.calls.extend([{}, {}])
        with self.assertRaises(ModelError):
            routed.ask("verify", "rubric", {}, {})
        jev.ask.assert_not_called()
        writer.ask.assert_not_called()

    def test_jev_distinguishes_contradiction_and_ambiguous(self):
        jev = Jev("dummy")
        jev.request = Mock(return_value={"summary_vi": {
            "type": "choice", "choice": "contradicted", "confidence": .95,
            "probabilities": {"contradicted": .98, "supported": .01, "insufficient": .01}}})
        out = jev.ask("verify", "rubric", {"evidence": "10", "draft": {"summary_vi": "20"}}, {})
        self.assertEqual(out["verdict"], "contradicted")
        self.assertFalse(out["supported"])
        jev.request.return_value["summary_vi"].update(
            confidence=.1, probabilities={"contradicted": .4, "supported": .31, "insufficient": .29}
        )
        with self.assertRaises(ModelError):
            jev.ask("verify", "rubric", {"evidence": "10", "draft": {"summary_vi": "20"}}, {})


if __name__ == "__main__":
    unittest.main()
