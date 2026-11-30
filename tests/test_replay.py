import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from baseline import run, unsupported_numbers


class FailIfCalled:
    calls = []

    def ask(self, *args):
        raise AssertionError("Do not call a model for a previously published item")


class ReplayTests(unittest.TestCase):
    def test_number_guard_checks_facts_not_wording(self):
        self.assertEqual(unsupported_numbers("Tỷ lệ 20% và giá 1.200.000 đồng", "20% and 1,200,000 VND"), [])
        self.assertEqual(unsupported_numbers("Tỷ lệ 25%", "20%"), ["25%"])
        self.assertEqual(unsupported_numbers("Tỷ lệ 20%", "20 patients"), ["20%"])
        self.assertEqual(unsupported_numbers("Tỷ lệ 25,5%", "25.5%"), [])

    def test_numeric_guard_runs_before_verifier(self):
        class InventedPrice:
            calls = []
            stages = []

            def ask(self, stage, *args):
                self.stages.append(stage)
                if stage == "classify":
                    return dict(scopes=["postpartum_care"], dimension="services", disposition="keep", reason="")
                if stage == "draft":
                    return dict(title_vi="Gói chăm sóc", summary_vi="Giá 25 triệu đồng.",
                                evidence_quote="Costs 20 million VND", specifications="", feedback="")
                raise AssertionError("Unexpected verifier call")

        with TemporaryDirectory() as tmp:
            row = dict(url="https://example.org/package", title="Postpartum care. Costs 20 million VND",
                       kind="article", group=["search"], published_at="2026-09-04")
            result = run([row], date(2026, 9, 7), Path(tmp), InventedPrice())
            self.assertEqual(result["stats"]["approved"], 0)
            self.assertEqual(result["stats"]["review"], 1)
            self.assertEqual(InventedPrice.stages, ["classify", "draft"])

    def test_history_prevents_republication_and_supports_partial_week(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            end = date(2026, 9, 7)
            row = dict(url="https://example.org/source", title="Care", kind="article", group=["search"],
                       published_at="2026-09-03")
            # Seed with an out-of-period run to obtain the same deterministic identity.
            import json
            run([row], date(2026, 9, 14), root / "older", FailIfCalled())
            record = json.loads((root / "older" / "decisions.json").read_text(encoding="utf-8"))[0]
            report = run([row], end, root / "test", FailIfCalled(), start=date(2026, 9, 1),
                         history={record["item_id"]})
            self.assertEqual(report["start"], "2026-09-01")
            self.assertEqual(report["stats"]["previously_published"], 1)
            self.assertEqual(report["model_attempts"], 0)
