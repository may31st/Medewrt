"""Langfuse Cloud tracing for MediReport (BC53), sent as OpenTelemetry (OTLP/HTTP JSON) with the standard library only.

Off unless a command calls `configure()` and the keys are set in .env:
    LANGFUSE_PUBLIC_KEY=pk-lf-...      LANGFUSE_SECRET_KEY=sk-lf-...
    LANGFUSE_BASE_URL=https://cloud.langfuse.com   (EU, default; US: https://us.cloud.langfuse.com)
    BC53_LANGFUSE=0                    turns tracing off without removing the keys
    BC53_LANGFUSE_CONTENT=1            explicitly opts CLI traces into capturing content (off by default)

One trace per command run (`run()`): the root span carries the week, variant and judge; every Luna and Jev attempt is
a "generation" under it, with model, input, output, token usage, cost, latency, attempt and status. Answers taken from
the local caches are not model calls and are not sent. Tracing never stops the report: export errors are counted and
shown by `status()`, which the weekly manifest records.

End-to-end runs (26/11/2026): run_weekly.ps1 and run_report.ps1 open one trace "medireport-weekly-run" per week and run and
time each step with `python telemetry.py step ...`. The step passes BC53_TRACE_ID / BC53_TRACE_PARENT to the command,
so a `run()` inside it joins that trace as a child span instead of starting its own. `stage()` splits a run into
stages (merging, screening, writing…); generations nest under the current stage. After collection, `collect-spans`
adds one span per source mode from collection.sqlite3 (route timings are already there; no per-route spans).

Endpoint and attribute names: https://langfuse.com/integrations/native/opentelemetry (checked 19/11/2026).
"""
import base64
import json
import os
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from datetime import datetime, timezone
from queue import Full, Queue
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

DEFAULT_BASE_URL = "https://cloud.langfuse.com"
PATH = "/api/public/otel/v1/traces"
MAX_CHARS = 12000  # per input/output attribute
BATCH = 100        # spans per request

_lock = threading.Lock()
_state = dict(enabled=False, sender=None, content=False, spans=[], trace_id=None, root_id=None, sent=0, errors=0,
              last_error=None, reason="not configured", join=None, stage=None)
HEX = set("0123456789abcdef")


_context = ContextVar("telemetry_state", default=None)
_exports = Queue(maxsize=32)
_export_thread = None


def _current():
    current = _context.get()
    return _state if current is None else current


def submit(pool, fn, *args):
    """Propagate the request trace to one worker task."""
    return pool.submit(copy_context().run, fn, *args)


def _export_worker():
    while True:
        sender, payload = _exports.get()
        try:
            sender(payload)
        except (OSError, ValueError):
            pass  # a telemetry outage should not delay a dashboard response
        finally:
            _exports.task_done()


@contextmanager
def request_run(name, *, background=True, **metadata):
    """An independent metadata-only dashboard trace with a bounded export queue."""
    global _export_thread
    token = _context.set(dict(_state, spans=[]))
    try:
        configure()
        _current()["content"] = False
        _current()["join"] = None
        if enabled() and background:
            sender = _current()["sender"]
            with _lock:
                if _export_thread is None:
                    _export_thread = threading.Thread(target=_export_worker, daemon=True)
                    _export_thread.start()

            def enqueue(payload):
                try:
                    _exports.put_nowait((sender, payload))
                except Full:
                    raise ValueError("telemetry queue full") from None

            _current()["sender"] = enqueue
        with run(name, metadata=metadata) as span:
            yield span
    finally:
        _context.reset(token)


def child_env():
    state = _current()
    trace = state["trace_id"]
    parent = (state["stage"] or {}).get("id") or state["root_id"]
    if not trace or not parent:
        return None
    return dict(os.environ, BC53_TRACE_ID=trace, BC53_TRACE_PARENT=parent)


def _hex(value, size):
    value = (value or "").strip().lower()
    return value if len(value) == size * 2 and set(value) <= HEX and set(value) != {"0"} else None


def _send_http(url, auth, payload):
    request = Request(url, data=payload, method="POST", headers={
        "Authorization": "Basic " + auth, "Content-Type": "application/json", "x-langfuse-ingestion-version": "4"})
    with urlopen(request, timeout=20) as response:
        response.read()


def _dotenv():
    """LANGFUSE_* and BC53_LANGFUSE* from the project .env (collect.py only loads BC53_ collector keys)."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
    found = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as handle:
            for line in handle:
                name, sep, value = line.strip().partition("=")
                if sep and (name.strip().startswith("LANGFUSE_") or name.strip().startswith("BC53_LANGFUSE")):
                    found[name.strip()] = value.strip().strip('"').strip("'")
    return found


def configure(env=None, sender=None):
    """Turn tracing on from the environment and the project .env (the process environment wins). Returns the
    status text. `env` replaces both (tests); `sender(url, auth, payload)` is for tests."""
    env = {**_dotenv(), **os.environ} if env is None else env
    public, secret = (env.get("LANGFUSE_PUBLIC_KEY") or "").strip(), (env.get("LANGFUSE_SECRET_KEY") or "").strip()
    base = (env.get("LANGFUSE_BASE_URL") or env.get("LANGFUSE_HOST") or DEFAULT_BASE_URL).strip().rstrip("/")
    with _lock:
        _current().update(enabled=False, spans=[], trace_id=None, root_id=None, sent=0, errors=0, last_error=None, stage=None)
        trace, parent = _hex(env.get("BC53_TRACE_ID"), 16), _hex(env.get("BC53_TRACE_PARENT"), 8)
        _current()["join"] = (trace, parent) if trace and parent else None
        if env.get("BC53_LANGFUSE", "").strip() == "0":
            _current()["reason"] = "turned off (BC53_LANGFUSE=0)"
        elif not public or not secret:
            _current()["reason"] = "no LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY"
        elif urlsplit(base).scheme != "https" and urlsplit(base).hostname not in {"localhost", "127.0.0.1"}:
            _current()["reason"] = "LANGFUSE_BASE_URL must be https"
        else:
            auth = base64.b64encode(f"{public}:{secret}".encode()).decode()
            send = sender or _send_http
            _current().update(enabled=True, reason="enabled", content=env.get("BC53_LANGFUSE_CONTENT", "").strip() == "1",
                          sender=lambda payload: send(base + PATH, auth, payload))
        return status()


def status():
    if not _current()["enabled"]:
        return "disabled: " + _current()["reason"]
    text = f"enabled, {_current()['sent']} spans sent"
    if _current()["errors"]:
        text += f", {_current()['errors']} export errors (last: {_current()['last_error']})"
    return text


def enabled():
    return _current()["enabled"]


def _new_id(size):
    return os.urandom(size).hex()


def _value(value):
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, (list, tuple)):
        return {"arrayValue": {"values": [_value(v) for v in value]}}
    return {"stringValue": str(value)}


def _text(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + f"… [cắt, dài {len(text)} ký tự]"


def _span(name, start_ns, end_ns, attributes, parent=None, error=None, trace_id=None, span_id=None):
    attrs = [{"key": key, "value": _value(value)} for key, value in attributes.items() if value is not None]
    span = {"traceId": trace_id or _current()["trace_id"], "spanId": span_id or _new_id(8), "name": name, "kind": 1,
            "startTimeUnixNano": str(start_ns), "endTimeUnixNano": str(max(end_ns, start_ns)), "attributes": attrs,
            "status": {"code": 2, "message": error[:500]} if error else {"code": 1}}
    if parent:
        span["parentSpanId"] = parent
    return span


def _queue(span):
    flush_now = False
    with _lock:
        _current()["spans"].append(span)
        flush_now = len(_current()["spans"]) >= BATCH
    if flush_now:
        flush()


def flush():
    """Send what is queued. Never raises."""
    with _lock:
        spans, _current()["spans"] = _current()["spans"], []
        sender = _current()["sender"]
    if not spans or not sender:
        return
    payload = json.dumps({"resourceSpans": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "medireport"}}]},
        "scopeSpans": [{"scope": {"name": "medireport.telemetry", "version": "1"}, "spans": spans}]}]},
        ensure_ascii=False).encode("utf-8")
    try:
        sender(payload)
        with _lock:
            _current()["sent"] += len(spans)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        with _lock:
            _current()["errors"] += 1
            _current()["last_error"] = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__


class Run:
    """The trace of one command run; set `output` before the block ends to show a summary on the root span."""

    def __init__(self, name, session_id, tags, metadata, input):
        self.name, self.session_id, self.tags, self.metadata, self.input = name, session_id, tags, metadata, input
        self.output, self.error = None, None
        self.trace_id = _current()["trace_id"]


@contextmanager
def run(name, session_id=None, tags=(), metadata=None, input=None):
    if not _current()["enabled"]:
        yield Run(name, session_id, tags, metadata, input)
        return
    join = _current()["join"]  # inside a step of run_weekly.ps1 / run_report.ps1: a child of that step, same trace
    with _lock:
        _current()["trace_id"], _current()["root_id"] = (join[0] if join else _new_id(16)), _new_id(8)
        _current()["stage"] = None
    current = Run(name, session_id, tags, metadata, input)
    start = time.time_ns()
    try:
        yield current
    except BaseException as exc:
        current.error = f"{type(exc).__name__}: {exc}" if _current()["content"] else type(exc).__name__
        raise
    finally:
        end_stage(current.error)
        attributes = {"langfuse.observation.type": "span", "langfuse.environment": "production"}
        if join:  # the weekly run owns the trace name, session and tags; this run keeps its own as observation metadata
            attributes["langfuse.observation.metadata.tags"] = ", ".join(tags) or None
            prefix = "langfuse.observation.metadata."
        else:
            attributes.update({"langfuse.trace.name": name, "langfuse.session.id": session_id,
                               "langfuse.trace.tags": list(tags) or None})
            prefix = "langfuse.trace.metadata."
        for key, value in (metadata or {}).items():
            attributes[prefix + key] = value if isinstance(value, (str, int, float, bool)) else _text(value)
        if _current()["content"]:
            attributes["langfuse.observation.input"] = _text(input) if input is not None else None
            attributes["langfuse.observation.output"] = _text(current.output) if current.output is not None else None
        if current.error:
            attributes.update({"langfuse.observation.level": "ERROR", "langfuse.observation.status_message": current.error})
        _queue(_span(name, start, time.time_ns(), attributes, error=current.error, span_id=_current()["root_id"],
                     parent=join[1] if join else None))
        flush()
        with _lock:
            _current()["trace_id"], _current()["root_id"] = None, None


def stage(name, **metadata):
    """Start a stage of the current run (the previous stage ends here). Model calls made from now on nest under it.
    A no-op outside `run()` or when tracing is off."""
    if not _current()["enabled"] or not _current()["root_id"]:
        return
    end_stage()
    with _lock:
        _current()["stage"] = dict(name=name, id=_new_id(8), start=time.time_ns(), metadata=metadata)


def end_stage(error=None):
    """End the open stage, if any (`run()` calls it at the end)."""
    with _lock:
        open_stage, _current()["stage"] = _current()["stage"], None
    if not open_stage or not _current()["enabled"]:
        return
    attributes = {"langfuse.observation.type": "span"}
    for key, value in open_stage["metadata"].items():
        if value is not None:
            attributes["langfuse.observation.metadata." + key] = value if isinstance(value, (str, int, float, bool)) else _text(value)
    if error:
        attributes.update({"langfuse.observation.level": "ERROR", "langfuse.observation.status_message": error})
    _queue(_span(open_stage["name"], open_stage["start"], time.time_ns(), attributes, parent=_current()["root_id"],
                 error=error, span_id=open_stage["id"]))


def generation(name, *, model, start_ns, end_ns, input=None, output=None, usage=None, cost=None, status="ok",
               parameters=None, metadata=None):
    """One model attempt. Outside `run()` it becomes its own one-span trace."""
    if not _current()["enabled"]:
        return
    try:
        open_stage = _current()["stage"]
        trace_id, parent = _current()["trace_id"], (open_stage["id"] if open_stage else _current()["root_id"])
        attributes = {"langfuse.observation.type": "generation", "langfuse.observation.model.name": model}
        if not trace_id:
            trace_id = _new_id(16)
            attributes["langfuse.trace.name"] = "medireport " + name
        if usage:
            attributes["langfuse.observation.usage_details"] = json.dumps(usage)
        if cost is not None:
            attributes["langfuse.observation.cost_details"] = json.dumps({"total": cost})
        if parameters:
            attributes["langfuse.observation.model.parameters"] = json.dumps(parameters)
        for key, value in (metadata or {}).items():
            if value is not None and (_current()["content"] or key in {"provider", "attempt", "elapsed_ms", "cached"}):
                attributes[f"langfuse.observation.metadata.{key}"] = value if isinstance(value, (str, int, float, bool)) else _text(value)
        if _current()["content"]:
            attributes["langfuse.observation.input"] = _text(input) if input is not None else None
            attributes["langfuse.observation.output"] = _text(output) if output is not None else None
        error = None if status == "ok" else status
        if error:
            attributes.update({"langfuse.observation.level": "ERROR", "langfuse.observation.status_message": error})
        _queue(_span(name, start_ns, end_ns, attributes, parent=parent, error=error, trace_id=trace_id))
    except Exception as exc:  # tracing must never break a model call
        with _lock:
            _current()["errors"] += 1
            _current()["last_error"] = type(exc).__name__


# ---- End-to-end weekly run (run_weekly.ps1 at 09:00, run_report.ps1 at 10:00) ---------------------------------------
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repository root
RUN_NAME = "medireport-weekly-run"
JOIN_HOURS = 20  # run_report.ps1 joins the trace that run_weekly.ps1 opened for the same week within this many hours


def _trace_file(week):
    return os.path.join(ROOT, "data", "logs", f"trace-{week}.json")


def _load(week):
    try:
        with open(_trace_file(week), encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _save(week, state):
    path = _trace_file(week)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=1)


def _trace_attrs(week):
    return {"langfuse.trace.name": RUN_NAME, "langfuse.session.id": f"week-{week}",
            "langfuse.trace.tags": ["weekly-run"], "langfuse.trace.metadata.week": week,
            "langfuse.environment": "production", "langfuse.observation.type": "span"}


def open_phase(week, name, new=False, now_ns=None):
    """Start a phase (one PowerShell script). `new` starts a fresh trace (run_weekly.ps1); otherwise the phase joins
    the week's trace when it was opened less than JOIN_HOURS ago (run_report.ps1 after run_weekly.ps1)."""
    now_ns = now_ns or time.time_ns()
    state = None if new else _load(week)
    if not state or now_ns - state.get("opened_ns", 0) > JOIN_HOURS * 3600 * 10**9 or not _hex(state.get("trace_id"), 16):
        state = dict(trace_id=_new_id(16), opened_ns=now_ns, phases={})
    state["phases"][name] = dict(id=_new_id(8), start_ns=now_ns)
    state["current"] = name
    _save(week, state)
    return state


def _phase(week):
    state = _load(week)
    if not state or state.get("current") not in state.get("phases", {}):
        state = open_phase(week, "Lượt chạy")  # a step run by hand without open: its own phase
    return state, state["phases"][state["current"]]


def close_phase(week, exit_code=0):
    state = _load(week)
    if not state or state.get("current") not in state.get("phases", {}):
        return
    name = state["current"]
    phase = state["phases"][name]
    end = time.time_ns()
    error = None if exit_code == 0 else f"exit {exit_code}"
    attributes = _trace_attrs(week)
    attributes["langfuse.observation.metadata.exit_code"] = exit_code
    if error:
        attributes.update({"langfuse.observation.level": "ERROR", "langfuse.observation.status_message": error})
    _queue(_span(name, phase["start_ns"], end, attributes, error=error, trace_id=state["trace_id"], span_id=phase["id"]))
    flush()
    state["current"], phase["end_ns"] = None, end
    _save(week, state)


def _mode_of_sources():
    try:
        with open(os.path.join(ROOT, "sources.json"), encoding="utf-8") as handle:
            registry = json.load(handle)
    except (OSError, ValueError):
        return {}
    return {sid: (entry.get("mode") or entry.get("source_group") or "khác") for sid, entry in registry.items()}


def collection_spans(start_ns, end_ns, database=None, mode_of=None):
    """One summary per source mode from collection.sqlite3 `runs` (observed_at = end of the route run, UTC)."""
    import sqlite3
    from datetime import datetime
    database = database or os.path.join(ROOT, "data", "collection.sqlite3")
    mode_of = _mode_of_sources() if mode_of is None else mode_of
    groups = {}
    db = sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT source_id, observed_at, status, found, added, duration_ms FROM runs").fetchall()
    finally:
        db.close()
    for source_id, observed_at, status_, found, added, duration in rows:
        try:
            end = int(datetime.fromisoformat(str(observed_at).replace("Z", "+00:00")).timestamp() * 10**9)
        except ValueError:
            continue
        if not start_ns <= end <= end_ns + 5 * 10**9:
            continue
        begin = end - int(duration or 0) * 10**6
        group = groups.setdefault(mode_of.get(source_id, "khác"), dict(start=begin, end=end, routes=set(), runs=0,
                                                                     errors=0, found=0, added=0, busy_ms=0))
        group.update(start=min(group["start"], begin), end=max(group["end"], end))
        group["routes"].add(source_id)
        group["runs"] += 1
        group["errors"] += status_ != "ok"
        group["found"] += found or 0
        group["added"] += added or 0
        group["busy_ms"] += int(duration or 0)
    return groups


def step(week, name, command, log=None, collect=False, config=None, sender=None, metric=None):
    """Run `command` as one step of the week's trace and return its exit code. Tracing never stops the command.
    `config` / `sender` go to configure() (tests)."""
    import subprocess
    env = dict(os.environ)
    traced = False
    try:
        configure(config, sender)
        if enabled():
            state, phase = _phase(week)
            span_id = _new_id(8)
            env.update(BC53_TRACE_ID=state["trace_id"], BC53_TRACE_PARENT=span_id)
            traced = True
    except Exception:  # noqa: BLE001 - the step must run even when tracing cannot start
        traced = False
    start, clock = time.time_ns(), time.perf_counter()
    out = open(log, "ab", buffering=0) if log else None
    try:
        code = subprocess.call(command, env=env, stdout=out, stderr=subprocess.STDOUT if out else None)
        end = time.time_ns()
        if out and metric:
            stamp = lambda ns: datetime.fromtimestamp(ns / 10**9, timezone.utc).isoformat()
            event = dict(key=metric, week=week, started=stamp(start), finished=stamp(end),
                         ms=round((time.perf_counter() - clock) * 1000), exit=code)
            try:
                out.write(("\nMEASURE " + json.dumps(event) + "\n").encode("utf-8"))
            except OSError:
                pass
    finally:
        if out:
            out.close()
    if not traced:
        return code
    try:
        error = None if code == 0 else f"exit {code}"
        attributes = {"langfuse.observation.type": "span", "langfuse.observation.metadata.exit_code": code,
                      "langfuse.observation.metadata.command": " ".join(command)[:500] if _current()["content"] else None}
        if error:
            attributes.update({"langfuse.observation.level": "WARNING", "langfuse.observation.status_message": error})
        if collect:
            groups = collection_spans(start, end)
            attributes.update({"langfuse.observation.metadata.routes": sum(len(g["routes"]) for g in groups.values()),
                               "langfuse.observation.metadata.route_errors": sum(g["errors"] for g in groups.values()),
                               "langfuse.observation.metadata.added": sum(g["added"] for g in groups.values())})
            for mode, g in sorted(groups.items()):
                group_attrs = {"langfuse.observation.type": "span",
                               "langfuse.observation.metadata.routes": len(g["routes"]),
                               "langfuse.observation.metadata.runs": g["runs"],
                               "langfuse.observation.metadata.errors": g["errors"],
                               "langfuse.observation.metadata.found": g["found"],
                               "langfuse.observation.metadata.added": g["added"],
                               "langfuse.observation.metadata.busy_seconds": round(g["busy_ms"] / 1000, 1)}
                if g["errors"]:
                    group_attrs.update({"langfuse.observation.level": "WARNING",
                                        "langfuse.observation.status_message": f"{g['errors']}/{g['runs']} lượt lỗi"})
                _queue(_span(f"Thu thập · {mode}", g["start"], g["end"], group_attrs, parent=span_id,
                             trace_id=state["trace_id"]))
        _queue(_span(name, start, end, attributes, parent=phase["id"], trace_id=state["trace_id"], span_id=span_id))
        flush()
    except Exception:  # noqa: BLE001 - a tracing error never changes the step's exit code
        pass
    return code


def main(argv=None):
    import argparse
    import sys
    parser = argparse.ArgumentParser(description="Langfuse trace of the weekly run (run_weekly.ps1, run_report.ps1)")
    sub = parser.add_subparsers(dest="action", required=True)
    o = sub.add_parser("open")
    o.add_argument("--week", required=True)
    o.add_argument("--name", required=True)
    o.add_argument("--new", action="store_true", help="start a fresh trace (run_weekly.ps1)")
    c = sub.add_parser("close")
    c.add_argument("--week", required=True)
    c.add_argument("--exit", type=int, default=0)
    s = sub.add_parser("step")
    s.add_argument("--week", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--log")
    s.add_argument("--collect", action="store_true", help="add one span per source mode from collection.sqlite3")
    s.add_argument("--metric", choices=("collect", "snapshot", "build"), help="record local duration for the dashboard")
    s.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.action == "step":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            parser.error("step cần một lệnh sau --")
        return step(args.week, args.name, command, log=args.log, collect=args.collect, metric=args.metric)
    try:
        configure()
        if enabled():
            if args.action == "open":
                open_phase(args.week, args.name, new=args.new)
            else:
                close_phase(args.week, args.exit)
    except Exception as exc:  # noqa: BLE001 - tracing never fails the weekly run
        print(f"telemetry {args.action}: {type(exc).__name__}: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
