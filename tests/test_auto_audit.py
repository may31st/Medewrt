import json
import tempfile
import unittest
from pathlib import Path

from auto_audit import distribution, drift_alerts, keep_rates, thresholds, weekly


def rec(group, hint, conf="medium"):
    return dict(url=f"https://x/{group}/{hint}/{id(object())}", group=[group], relevance_hint=hint, country_confidence=conf)


class AutoAuditTest(unittest.TestCase):
    def test_drift_needs_two_previous_weeks_and_a_15_point_jump(self):
        steady = distribution([rec("search", "high")] * 6 + [rec("search", "low")] * 4)
        noisy = distribution([rec("search", "high")] * 2 + [rec("search", "low")] * 8)
        self.assertEqual(drift_alerts(noisy, [dict(distribution=steady)]), [])
        alerts = drift_alerts(noisy, [dict(distribution=steady), dict(distribution=steady)])
        self.assertTrue(any("rel:high" in a for a in alerts) and any("rel:low" in a for a in alerts))
        self.assertEqual(drift_alerts(steady, [dict(distribution=steady)] * 3), [])

    def test_keep_rates_ignore_undecided(self):
        results = [dict(hint="high", verdict="keep"), dict(hint="high", verdict="reject"), dict(hint="high", verdict="uncertain"),
                   dict(hint="low", verdict="no_evidence")]
        self.assertEqual(keep_rates(results), dict(high=0.5, medium=None, low=None))

    def test_alert_bands_come_from_a_good_enough_calibration(self):
        self.assertIsNone(thresholds(None))
        self.assertIsNone(thresholds(dict(agreement=0.66, keep_rates=dict(high=0.5, low=0.0))))
        self.assertEqual(thresholds(dict(agreement=0.8, keep_rates=dict(high=0.48, low=0.0))), dict(high_min=0.23, low_max=0.25))

    def test_weekly_without_jev_writes_report_history_and_volume_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            snapshot = tmp / "items-2026-11-16_2026-11-22.jsonl"
            snapshot.write_text("\n".join(json.dumps(rec("search", "high")) for _ in range(3)) + "\n", encoding="utf-8")
            history = tmp / "audit_history.jsonl"
            history.write_text("\n".join(json.dumps(dict(records=100, distribution={})) for _ in range(2)) + "\n", encoding="utf-8")
            entry = weekly(snapshot, 36, 1, None, history, tmp / "reports")
            self.assertEqual(entry["week"], "2026-11-16_2026-11-22")
            self.assertTrue(any("dưới một nửa" in a for a in entry["alerts"]))
            self.assertEqual(len(history.read_text(encoding="utf-8").splitlines()), 3)
            self.assertTrue((tmp / "reports" / "audit-2026-11-16_2026-11-22.md").exists())


if __name__ == "__main__":
    unittest.main()
