import email
import email.policy
import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook

from baseline import eligible, run
from delivery import recipient_settings
from luna import estimate_cost


class FakeLuna:
    calls = []

    def ask(self, stage, prompt, data, schema):
        if stage == "classify":
            return dict(scopes=["postpartum_care"], dimension="services", reason="Liên quan")
        if stage == "draft":
            return dict(title_vi="Chăm sóc sau sinh tại nhà", summary_vi="Chủ đề chăm sóc sau sinh tại nhà.",
                        evidence_quote="Postpartum care at home", specifications="", feedback="")
        return dict(supported=self.supported, reason="Chưa đủ bằng chứng")


class BaselineTest(unittest.TestCase):
    def test_week_boundaries(self):
        start, end = date(2026, 11, 2), date(2026, 11, 9)
        for stamp, result in [
            ("2026-11-01T16:59:59Z", False), ("2026-11-01T17:00:00Z", True),
            ("2026-11-08T16:59:59Z", True), ("2026-11-08T17:00:00Z", False),
            ("2026-11-08", True), (None, False), ("2026-11", False),
        ]:
            self.assertEqual(eligible(stamp, start, end), result)

    def test_cost_uses_exclusive_token_buckets(self):
        usage = dict(input_tokens=1000, output_tokens=100,
                     input_tokens_details=dict(cached_tokens=200, cache_write_tokens=100))
        self.assertAlmostEqual(estimate_cost(usage), 0.0001345)
        self.assertIsNone(estimate_cost({}))

    def test_pipeline_artifacts_and_evidence_gate(self):
        rows = [
            dict(url="https://doi.org/10.1234/demo", title="Postpartum care at home", kind="research",
                 published_at="2026-11-05", group=["search"], doi="10.1234/demo"),
            dict(url="https://pubmed.ncbi.nlm.nih.gov/123/", title="Postpartum care at home", kind="research",
                 published_at="2026-11-05", group=["search"], doi="10.1234/DEMO"),
            dict(url="https://example.org/post", title="=FORMULA()", kind="article",
                 published_at=None, group=["web_crawl"]),
            dict(url="https://example.org/social", title="Social comment", kind="comment",
                 published_at="2026-11-08", group=["social_community"]),
        ]
        for supported in (False, True):
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                provider = FakeLuna()
                provider.supported = supported
                settings = folder / "delivery.sqlite3"
                recipient_settings(settings, email="first@example.com", add=True)
                recipient_settings(settings, email="second@example.com", add=True)
                first, second = recipient_settings(settings)
                recipient_settings(settings, email=first["email"], enabled=False)
                recipients = [row["email"] for row in recipient_settings(settings) if row["enabled"]]
                manifest = run(rows, date(2026, 11, 9), folder, provider, recipients=recipients)
                self.assertEqual(manifest["stats"]["approved"], int(supported))
                self.assertEqual(manifest["stats"]["review"], 3-int(supported))
                self.assertEqual(manifest["stats"]["merged"], 1)
                self.assertEqual(manifest["profile"], "baseline")
                workbook = load_workbook(folder / "BC53.xlsx")
                self.assertEqual(workbook.sheetnames, ["Danh sách tin", "Tổng hợp kỳ"])
                cell = next(cell for cell in workbook["Danh sách tin"]["B"] if cell.value == "=FORMULA()")
                self.assertEqual(cell.data_type, "s")
                message = email.message_from_bytes((folder / "BC53.eml").read_bytes(), policy=email.policy.default)
                self.assertEqual([address.addr_spec for address in message["Bcc"].addresses], [second["email"]])
                self.assertEqual(next(message.iter_attachments()).get_payload(decode=True), (folder / "BC53.xlsx").read_bytes())
                decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
                self.assertTrue(any("bài cha" in x["reason"] for x in decisions))
                with self.assertRaises(ValueError):
                    run(rows, date(2026, 11, 9), folder, provider)


if __name__ == "__main__":
    unittest.main()
