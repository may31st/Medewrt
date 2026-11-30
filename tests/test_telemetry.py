"""Langfuse Cloud tracing (telemetry.py): OTLP JSON shape, on/off rules, content switch, failures never raise."""
import io
import json
import unittest
from unittest import mock

import jev as jev_module
import luna as luna_module
import telemetry

KEYS = {"LANGFUSE_PUBLIC_KEY": "pk-lf-test", "LANGFUSE_SECRET_KEY": "sk-lf-test"}


class Sink:
    def __init__(self, fail=False):
        self.payloads, self.fail = [], fail

    def __call__(self, url, auth, payload):
        if self.fail:
            raise OSError("down")
        self.url, self.auth = url, auth
        self.payloads.append(json.loads(payload))

    def spans(self):
        return [s for p in self.payloads for r in p["resourceSpans"] for ss in r["scopeSpans"] for s in ss["spans"]]


def attrs(span):
    out = {}
    for a in span["attributes"]:
        value = a["value"]
        out[a["key"]] = next(iter(value.values()))
    return out


class Switches(unittest.TestCase):
    def tearDown(self):
        telemetry.configure({})

    def test_off_without_keys_or_when_turned_off(self):
        self.assertTrue(telemetry.configure({}).startswith("disabled"))
        self.assertTrue(telemetry.configure({**KEYS, "BC53_LANGFUSE": "0"}).startswith("disabled"))
        self.assertTrue(telemetry.configure({**KEYS, "LANGFUSE_BASE_URL": "http://evil.example"}).startswith("disabled"))
        telemetry.generation("draft", model="m", start_ns=1, end_ns=2)  # no-op, no error
        self.assertFalse(telemetry.enabled())

    def test_endpoint_and_auth(self):
        sink = Sink()
        telemetry.configure({**KEYS, "LANGFUSE_BASE_URL": "https://us.cloud.langfuse.com/"}, sender=sink)
        with telemetry.run("t"):
            pass
        self.assertEqual(sink.url, "https://us.cloud.langfuse.com/api/public/otel/v1/traces")
        self.assertEqual(sink.auth, "cGstbGYtdGVzdDpzay1sZi10ZXN0")  # base64("pk-lf-test:sk-lf-test")


class Shape(unittest.TestCase):
    def tearDown(self):
        telemetry.configure({})

    def test_run_holds_generations_with_usage_cost_and_content(self):
        sink = Sink()
        telemetry.configure({**KEYS, "BC53_LANGFUSE_CONTENT": "1"}, sender=sink)
        with telemetry.run("medireport-weekly-build", session_id="week-2026-11-09", tags=["variant:v1"],
                           metadata=dict(week="2026-11-09"), input={"week": "2026-11-09"}) as trace:
            telemetry.generation("draft", model="gpt-6-luna", start_ns=10, end_ns=20, input={"q": "x"},
                                 output={"a": "y"}, usage={"input": 5, "output": 3}, cost=0.0001)
            telemetry.generation("verify", model="gpt-6-luna", start_ns=30, end_ns=40, status="http_429")
            trace.output = {"in_file": 3}
        spans = sink.spans()
        self.assertEqual(len(spans), 3)
        root = next(s for s in spans if "parentSpanId" not in s)
        draft, failed = (s for s in spans if s.get("parentSpanId") == root["spanId"])
        self.assertEqual({s["traceId"] for s in spans}, {root["traceId"]})
        self.assertEqual(len(root["traceId"]), 32)
        a = attrs(root)
        self.assertEqual(a["langfuse.session.id"], "week-2026-11-09")
        self.assertEqual(a["langfuse.trace.tags"], {"values": [{"stringValue": "variant:v1"}]})
        self.assertEqual(json.loads(a["langfuse.observation.output"]), {"in_file": 3})
        d = attrs(draft)
        self.assertEqual(d["langfuse.observation.type"], "generation")
        self.assertEqual(json.loads(d["langfuse.observation.usage_details"]), {"input": 5, "output": 3})
        self.assertEqual(json.loads(d["langfuse.observation.cost_details"]), {"total": 0.0001})
        self.assertEqual(json.loads(d["langfuse.observation.output"]), {"a": "y"})
        self.assertEqual(attrs(failed)["langfuse.observation.level"], "ERROR")
        self.assertEqual(failed["status"]["code"], 2)

    def test_content_switch_sends_metadata_only(self):
        sink = Sink()
        telemetry.configure({**KEYS, "BC53_LANGFUSE_CONTENT": "0"}, sender=sink)
        with telemetry.run("t", input="secret prompt"):
            telemetry.generation("draft", model="m", start_ns=1, end_ns=2, input="secret", output="answer", cost=0.1)
        for span in sink.spans():
            self.assertFalse({"langfuse.observation.input", "langfuse.observation.output"} & set(attrs(span)))
        self.assertIn("langfuse.observation.cost_details", attrs(sink.spans()[0]))

    def test_export_failure_is_counted_not_raised(self):
        telemetry.configure(KEYS, sender=Sink(fail=True))
        with telemetry.run("t"):
            telemetry.generation("draft", model="m", start_ns=1, end_ns=2)
        self.assertIn("export errors", telemetry.status())

    def test_parallel_requests_keep_private_and_separate_traces(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        sink = Sink()
        barrier = Barrier(2)

        def one_request(name):
            with telemetry.request_run(name):
                telemetry.stage("work")
                barrier.wait(timeout=5)
                with ThreadPoolExecutor(1) as workers:
                    telemetry.submit(workers, lambda: telemetry.generation("worker", model="test",
                                     start_ns=1, end_ns=2, input="test-private-input")).result()

        with mock.patch.object(telemetry, "_dotenv", return_value={**KEYS, "BC53_LANGFUSE_CONTENT": "1"}), \
             mock.patch.object(telemetry, "_send_http", side_effect=sink):
            with ThreadPoolExecutor(2) as clients:
                list(clients.map(one_request, ["request-a", "request-b"]))
            telemetry._exports.join()
        spans = sink.spans()
        self.assertEqual(len(spans), 6)
        self.assertEqual(len({row["traceId"] for row in spans}), 2)
        for root in (row for row in spans if "parentSpanId" not in row):
            stage = next(row for row in spans if row.get("parentSpanId") == root["spanId"])
            generation = next(row for row in spans if row.get("parentSpanId") == stage["spanId"])
            self.assertEqual(root["traceId"], generation["traceId"])
            self.assertNotIn("langfuse.observation.input", attrs(generation))

    def test_long_text_is_cut(self):
        sink = Sink()
        telemetry.configure({**KEYS, "BC53_LANGFUSE_CONTENT": "1"}, sender=sink)
        telemetry.generation("draft", model="m", start_ns=1, end_ns=2, input="x" * 50000)
        telemetry.flush()
        self.assertLess(len(attrs(sink.spans()[0])["langfuse.observation.input"]), telemetry.MAX_CHARS + 100)


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ModelHooks(unittest.TestCase):
    def tearDown(self):
        telemetry.configure({})

    def test_luna_attempt_becomes_a_generation(self):
        body = {"status": "completed", "model": "gpt-6-luna", "id": "resp_1",
                "usage": {"input_tokens": 100, "output_tokens": 20, "input_tokens_details": {"cached_tokens": 40}},
                "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps({"ok": True})}]}]}
        opener = mock.Mock()
        opener.open.return_value = Response(json.dumps(body).encode())
        sink = Sink()
        telemetry.configure({**KEYS, "BC53_LANGFUSE_CONTENT": "1"}, sender=sink)
        with mock.patch.object(luna_module, "build_opener", return_value=opener):
            schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
                      "additionalProperties": False}
            luna_module.Luna("k").ask("draft", "prompt", {"text": "evidence"}, schema)
        telemetry.flush()
        g = attrs(sink.spans()[0])
        self.assertEqual(json.loads(g["langfuse.observation.usage_details"]),
                         {"input": 60, "input_cached_tokens": 40, "input_cache_write_tokens": 0, "output": 20})
        self.assertEqual(json.loads(g["langfuse.observation.output"]), {"ok": True})
        self.assertIn("evidence", g["langfuse.observation.input"])
        self.assertEqual(g["langfuse.observation.metadata.response_id"], "resp_1")

    def test_jev_attempt_becomes_a_generation(self):
        body = {"model": "jev-1.14.0", "usage": {"input_tokens": 300},
                "answers": {"scope": {"type": "noul", "noul": 0.9}}}
        opener = mock.Mock()
        opener.open.return_value = Response(json.dumps(body).encode())
        sink = Sink()
        telemetry.configure({**KEYS, "BC53_LANGFUSE_CONTENT": "1"}, sender=sink)
        with mock.patch.object(jev_module, "build_opener", return_value=opener):
            jev_module.Jev("k").call("screen", {"content": "c"}, {"scope": {"type": "noul", "question": "q"}})
        telemetry.flush()
        g = attrs(sink.spans()[0])
        self.assertEqual(g["langfuse.observation.model.name"], "jev-1.14.0")
        self.assertEqual(json.loads(g["langfuse.observation.output"]), {"scope": {"type": "noul", "noul": 0.9}})
        self.assertEqual(json.loads(g["langfuse.observation.usage_details"]), {"input": 300})


class WeeklyRun(unittest.TestCase):
    """End-to-end trace of run_weekly.ps1 + run_report.ps1 (26/11/2026)."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        import os
        patcher = mock.patch.object(telemetry, "_trace_file", lambda week: os.path.join(self.tmp.name, f"trace-{week}.json"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        telemetry.configure({})

    def test_run_inside_a_step_joins_the_trace_and_stages_hold_generations(self):
        sink = Sink()
        trace, parent = "ab" * 16, "cd" * 8
        telemetry.configure({**KEYS, "BC53_TRACE_ID": trace, "BC53_TRACE_PARENT": parent}, sender=sink)
        with telemetry.run("medireport-weekly-build", session_id="week-2026-11-16", tags=["variant:v4"]):
            telemetry.stage("Sàng lọc", stories=3)
            telemetry.generation("screen", model="jev", start_ns=1, end_ns=2)
            telemetry.stage("Xếp hạng")
        spans = {s["name"]: s for s in sink.spans()}
        root, screening, ranking, call = (spans[n] for n in ("medireport-weekly-build", "Sàng lọc", "Xếp hạng", "screen"))
        self.assertTrue(all(s["traceId"] == trace for s in spans.values()))
        self.assertEqual(root["parentSpanId"], parent)
        self.assertNotIn("langfuse.trace.name", attrs(root))  # the weekly run names the trace
        self.assertEqual(screening["parentSpanId"], root["spanId"])
        self.assertEqual(ranking["parentSpanId"], root["spanId"])
        self.assertEqual(call["parentSpanId"], screening["spanId"])
        self.assertEqual(attrs(screening)["langfuse.observation.metadata.stories"], "3")

    def test_bad_trace_ids_are_ignored(self):
        sink = Sink()
        telemetry.configure({**KEYS, "BC53_TRACE_ID": "xyz", "BC53_TRACE_PARENT": "cd" * 8}, sender=sink)
        with telemetry.run("medireport-weekly-build"):
            pass
        root = sink.spans()[0]
        self.assertNotIn("parentSpanId", root)
        self.assertEqual(attrs(root)["langfuse.trace.name"], "medireport-weekly-build")

    def test_steps_and_phases_of_both_scripts_share_one_trace(self):
        import os
        import sys
        sink = Sink()
        telemetry.configure(KEYS, sender=sink)
        telemetry.open_phase("2026-11-16", "09:00", new=True)
        log = os.path.join(self.tmp.name, "run.log")
        code = telemetry.step("2026-11-16", "Dựng báo cáo",
                              [sys.executable, "-c", "import os,sys; print(os.environ['BC53_TRACE_PARENT']); sys.exit(3)"],
                              log=log, config=KEYS, sender=sink)
        self.assertEqual(code, 3)  # the command's exit code, unchanged
        telemetry.close_phase("2026-11-16", 0)
        telemetry.open_phase("2026-11-16", "10:00")  # run_report.ps1 joins
        telemetry.step("2026-11-16", "Gửi email", [sys.executable, "-c", "pass"], config=KEYS, sender=sink)
        telemetry.close_phase("2026-11-16", 0)
        spans = {s["name"]: s for s in sink.spans()}
        self.assertEqual({s["traceId"] for s in spans.values()}, {spans["09:00"]["traceId"]})
        self.assertEqual(spans["Dựng báo cáo"]["parentSpanId"], spans["09:00"]["spanId"])
        self.assertEqual(spans["Gửi email"]["parentSpanId"], spans["10:00"]["spanId"])
        with open(log, encoding="utf-8") as handle:
            self.assertEqual(handle.read().strip(), spans["Dựng báo cáo"]["spanId"])  # the command got its parent
        self.assertEqual(attrs(spans["Dựng báo cáo"])["langfuse.observation.level"], "WARNING")
        self.assertEqual(attrs(spans["09:00"])["langfuse.trace.name"], "medireport-weekly-run")

    def test_a_new_weekly_run_starts_a_new_trace(self):
        first = telemetry.open_phase("2026-11-16", "09:00", new=True)["trace_id"]
        self.assertNotEqual(telemetry.open_phase("2026-11-16", "09:00", new=True)["trace_id"], first)
        late = telemetry.open_phase("2026-11-23", "09:00", new=True)
        joined = telemetry.open_phase("2026-11-23", "10:00", now_ns=late["opened_ns"] + 21 * 3600 * 10**9)
        self.assertNotEqual(joined["trace_id"], late["trace_id"])  # too late to join

    def test_step_without_keys_just_runs_the_command(self):
        import sys
        self.assertEqual(telemetry.step("2026-11-16", "x", [sys.executable, "-c", "raise SystemExit(4)"], config={}), 4)

    def test_step_records_local_metric_without_langfuse(self):
        import sys
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            log = Path(tmp) / "weekly.log"
            code = telemetry.step("2026-11-23", "Cắt tuần", [sys.executable, "-c", "print('snapshot')"],
                                  log=log, config={}, metric="snapshot")
            line = next(line for line in log.read_text(encoding="utf-8").splitlines() if line.startswith("MEASURE "))
        result = json.loads(line.removeprefix("MEASURE "))
        self.assertEqual((code, result["week"], result["key"], result["exit"]), (0, "2026-11-23", "snapshot", 0))
        self.assertGreaterEqual(result["ms"], 0)

    def test_collection_spans_group_runs_by_mode(self):
        import os
        import sqlite3
        from datetime import datetime, timezone
        path = os.path.join(self.tmp.name, "c.sqlite3")
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, source_id TEXT, observed_at TEXT, status TEXT, found INTEGER,"
                   " added INTEGER, changed INTEGER, detail TEXT, duration_ms INTEGER)")
        rows = [("A", "2026-11-23T02:10:00+00:00", "ok", 10, 4, 60000), ("B", "2026-11-23T02:20:00+00:00", "error", 0, 0, 120000),
                ("C", "2026-11-23T02:05:00+00:00", "ok", 5, 5, 1000), ("A", "2026-11-01T00:00:00+00:00", "ok", 1, 1, 10)]
        db.executemany("INSERT INTO runs(source_id,observed_at,status,found,added,duration_ms) VALUES (?,?,?,?,?,?)", rows)
        db.commit()
        db.close()
        ns = lambda text: int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp() * 10**9)
        groups = telemetry.collection_spans(ns("2026-11-23T02:00:00"), ns("2026-11-23T03:00:00"), database=path,
                                            mode_of={"A": "x", "B": "x", "C": "apify"})
        self.assertEqual(set(groups), {"x", "apify"})
        x = groups["x"]
        self.assertEqual((x["runs"], x["errors"], x["added"]), (2, 1, 4))  # the old run of A is outside the window
        self.assertEqual(x["start"], ns("2026-11-23T02:09:00"))
        self.assertEqual(x["end"], ns("2026-11-23T02:20:00"))


if __name__ == "__main__":
    unittest.main()
