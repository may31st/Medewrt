"""Week 23-29/11/2026: the fixed ceiling of 3,000 calls per model client ran out mid-build. 830 of 1,381 kept stories
got no ranking score, and the manifest still said jev_errors = 0."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import weekly_report as W
from jev import Jev
from luna import Luna, ModelError
import test_upgrade_v3
from test_variant_v2 import ScriptedJev


class CallBudget(unittest.TestCase):
    def test_budget_covers_every_call_site_of_the_build(self):
        # Successful calls per client in the worst case, n = records in the snapshot:
        # judge: 800 merge pairs + 1 screen each; detail: detail, conflict, 2 verifies each + 300 top-25 pairs;
        # Luna: 1 classify, 2 scope review, 3 drafts, 2 verifies, 1 conflict note each.
        for n in (0, 300, 2430, 3716, 10000):
            with self.subTest(records=n):
                self.assertGreaterEqual(W.call_budget(n), max(800 + n, 4 * n + 300, 9 * n))
                self.assertGreaterEqual(W.call_budget(n), 3000)

    def test_refused_calls_are_counted_without_touching_the_network(self):
        jev, luna = Jev("k", max_calls=0), Luna("k", max_calls=0)
        with self.assertRaises(ModelError):
            jev.call("screen", {}, {})
        with tempfile.TemporaryDirectory() as tmp:
            cached = W.CachedModel(luna, Path(tmp) / "cache.jsonl")
            with self.assertRaises(ModelError):
                cached.ask("draft", "p", {}, {"required": []})
            self.assertEqual(cached.refused, ["draft"])
        self.assertEqual((jev.refused, jev.calls, luna.calls), (["screen"], [], []))

    def test_command_sizes_every_client_from_the_snapshot(self):
        seen = {}

        class Stop(Exception):
            pass

        def fake_build(monday, *, jev, luna, scope_jev, detail_jev, **options):
            seen.update(judge=jev.max_calls, scope=scope_jev.max_calls, detail=detail_jev.max_calls,
                        luna=luna.max_calls)
            raise Stop

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            snapshot = W.snapshot_paths(W.date(2026, 11, 30), folder)[0]
            snapshot.write_text("".join(json.dumps({"url": f"u{i}", "title": "a b"}, ensure_ascii=False) + "\n"
                                        for i in range(1000)), encoding="utf-8")
            argv = ["weekly_report.py", "build", "--week", "2026-11-30", "--snapshot-dir", tmp,
                    "--out-base", str(folder / "out")]
            with mock.patch.dict(os.environ), mock.patch.object(sys, "argv", argv), \
                    mock.patch("eval_screen.env", return_value="k"), mock.patch.object(W, "build", fake_build), \
                    mock.patch.object(W, "CachedModel", lambda model, path: model), \
                    mock.patch.object(W.telemetry, "configure"):
                with self.assertRaises(Stop):
                    W.main()
        self.assertEqual(seen, dict.fromkeys(("judge", "scope", "detail", "luna"), W.call_budget(1000)))


class ManifestCounts(unittest.TestCase):
    build = test_upgrade_v3.BuildV3.build

    def test_cap_hits_reach_the_manifest(self):
        manifest, _, _ = self.build("v4", ScriptedJev(), sjf_only=True, detail_jev=Jev("k", max_calls=0))
        self.assertGreaterEqual(manifest["call_limit_hits"]["jev"], 2)  # at least the two detail requests
        self.assertEqual(manifest["call_limit_hits"]["luna"], 0)

    def test_normal_build_has_no_cap_hits(self):
        manifest, _, _ = self.build("v4", ScriptedJev(), sjf_only=True, detail_jev=ScriptedJev())
        self.assertEqual(manifest["call_limit_hits"], {"jev": 0, "luna": 0})


if __name__ == "__main__":
    unittest.main()
