"""Loopback dashboard for BC53 (rebuilt 20/11/2026).

    python -X utf8 -B dashboard_server.py [--port 8768]   →  http://localhost:8768

Read-only pages read dashboard_data.py. The only writers are the Gmail recipient list and manual runs
(collect, build, send); a send must carry the exact list of enabled recipients the confirmation showed.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import chat_history
import telemetry
import range_report
import dashboard_auth as auth
import schedule_admin
import scope_review_queue
import story_review
import store
import chatbot
import dashboard_data as data
from delivery import excel_emails, import_recipients, recipient_settings
from filters import matches
import subscriptions
import url_blocklist
import watchlist
import report_email

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
PRESENTATION_MD = ROOT / "docs" / "MediReport BC53 - Noi dung trinh bay.md"
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/charts.js": ("charts.js", "text/javascript; charset=utf-8"),
          **{f"/{n}": (n, "image/webp") for n in ("art.webp", "logo-light.webp", "logo-dark.webp", "toggle-light.webp", "toggle-dark.webp")}}
ARTIFACTS = {"BC53.xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
             "BC53.eml": "message/rfc822"}
VERSIONED_ASSETS = ("/style.css", "/charts.js", "/app.js")
JOBS = ROOT / "data" / "manual_runs"
JOB_KINDS = {
    "build": ("Dựng lại báo cáo", lambda week: [sys.executable, "-X", "utf8", "-B", "src/weekly_report.py", "build", "--week", week]),
    "collect": ("Thu thập và dựng báo cáo", lambda week: ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                                         str(ROOT / "scripts/windows/run_weekly.ps1"), "-WeekStart", week]),
    "send": ("Gửi email báo cáo", lambda week: [sys.executable, "-X", "utf8", "-B", "src/weekly_report.py", "send", "--week", week]),
}
# Custom period (owner 26/11/2026): any days, at most range_report.MAX_DAYS. Reports go to reports/custom/<from>_<through>.
RANGE_KINDS = {
    "build": ("Dựng báo cáo theo kỳ", lambda a, b: [sys.executable, "-X", "utf8", "-B", "src/range_report.py", "--from", a, "--through", b]),
    "collect": ("Thu thập rồi dựng báo cáo theo kỳ", lambda a, b: [sys.executable, "-X", "utf8", "-B", "src/range_report.py", "--from", a,
                                                                   "--through", b, "--collect"]),
    "send": ("Gửi email báo cáo theo kỳ", lambda a, b: [sys.executable, "-X", "utf8", "-B", "src/weekly_report.py", "send", "--from", a,
                                                       "--through", b]),
}
CUSTOM_REPORTS = ROOT / "reports" / "custom"


def _day(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError(f"{name} phải dạng YYYY-MM-DD.")
    return date.fromisoformat(value)


def _period(body):
    """("week", monday, None) or ("range", from, through), checked."""
    if body.get("from") is not None or body.get("through") is not None:
        a, b = _day(body.get("from"), "Ngày bắt đầu"), _day(body.get("through"), "Ngày kết thúc")
        range_report.check(a, b)
        return "range", str(a), str(b)
    week = body.get("week")
    if not isinstance(week, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", week) or date.fromisoformat(week).weekday():
        raise ValueError("Tuần phải là một ngày thứ Hai (YYYY-MM-DD).")
    return "week", week, None


def _run_key(scope, a, b):
    return f"range-{a}_{b}" if scope == "range" else f"weekly-{a}"


def _report_folder(scope, a, b):
    return CUSTOM_REPORTS / f"{a}_{b}" if scope == "range" else data.week_folder(a)[0]


def send_preview(args):
    """What a send would do: report size, and which enabled addresses already got this period (they are skipped
    unless the admin chooses to send again)."""
    scope, a, b = _period({k: args.get(k) for k in ("week", "from", "through") if args.get(k)})
    folder = _report_folder(scope, a, b)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    import report_operations
    states = report_operations.delivery_states(_run_key(scope, a, b))
    rows = [dict(email=r["email"], already=states.get(r["email"]) == "sent") for r in recipient_settings() if r["enabled"]]
    return dict(scope=scope, start=a, end=b or str(date.fromisoformat(a) + timedelta(days=6)), in_file=manifest.get("in_file"),
                built_at=manifest.get("built_at"), recipients=rows)


def custom_reports():
    out = []
    for folder in sorted(CUSTOM_REPORTS.glob("*_*"), reverse=True) if CUSTOM_REPORTS.exists() else []:
        m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})", folder.name)
        if m and (folder / "manifest.json").exists():
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            out.append(dict(start=m.group(1), end=m.group(2), in_file=manifest.get("in_file"), built_at=manifest.get("built_at")))
    return out
_job_lock = threading.Lock()


# ---------------------------------------------------------------- manual runs

def _jobs():
    JOBS.mkdir(parents=True, exist_ok=True)
    out = []
    for path in sorted(JOBS.glob("*.json"), reverse=True)[:30]:
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            continue
    return out


def _tail(job, lines=60):
    path = JOBS / job["log"]
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(text[-lines:])


def jobs_view():
    jobs = _jobs()
    running = next((j for j in jobs if j.get("finished") is None), None)
    return dict(jobs=jobs, running=running, tail=_tail(running or jobs[0]) if jobs else "")


def _watch(job, process, log):
    code = process.wait()
    log.close()
    job.update(finished=datetime.now(timezone.utc).isoformat(timespec="seconds"), exit=code)
    (JOBS / f"{job['id']}.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")


def _fresh_env():
    """Environment for a job with .env read now: the server may have loaded an older .env (e.g. through Kite), and
    the scripts' own loader never overrides a value already set, so a renewed Gmail token would be ignored (26/11)."""
    env = dict(os.environ)
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() and not name.strip().startswith("#"):
                env[name.strip()] = value.strip()
    return env


def launch_job(body):
    kind = body.get("kind")
    if kind not in JOB_KINDS:
        raise ValueError("Tác vụ không hợp lệ.")
    scope, a, b = _period(body)
    week = a
    resend = body.get("resend") is True
    if kind == "send":
        enabled = sorted(r["email"] for r in recipient_settings() if r["enabled"])
        if body.get("confirm") is not True or sorted(body.get("recipients") or []) != enabled:
            raise ValueError("Danh sách người nhận đã thay đổi. Mở lại hộp xác nhận rồi gửi.")
        if not enabled:
            raise ValueError("Chưa bật người nhận nào.")
        if scope == "week" and week not in {w["monday"] for w in data.weeks() if w["kind"] == "official"}:
            raise ValueError("Tuần này chưa có báo cáo chính thức để gửi.")
        if scope == "range" and not (CUSTOM_REPORTS / f"{a}_{b}" / "manifest.json").exists():
            raise ValueError("Kỳ này chưa có báo cáo. Chạy \"Dựng báo cáo\" cho đúng khoảng ngày này trước.")
    with _job_lock:
        if any(j.get("finished") is None for j in _jobs()):
            raise ValueError("Đang có một tác vụ chạy. Đợi tác vụ đó xong rồi chạy tiếp.")
        stamp = datetime.now(timezone.utc)
        job_id = stamp.strftime("%Y%m%dT%H%M%S") + "-" + kind
        label, command = JOB_KINDS[kind][0], JOB_KINDS[kind][1](week)
        if scope == "range":
            label, command = RANGE_KINDS[kind][0], RANGE_KINDS[kind][1](a, b)
        if kind == "send" and resend:
            command = command + ["--resend"]
            label += " (gửi lại)"
        job = dict(id=job_id, kind=kind, label=label, week=week, start=a, end=b, scope=scope, resend=resend and kind == "send",
                   log=f"{job_id}.log", started=stamp.isoformat(timespec="seconds"), finished=None, exit=None,
                   recipients=body.get("recipients") if kind == "send" else None)
        log = (JOBS / job["log"]).open("w", encoding="utf-8")
        process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=_fresh_env(),
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        job["pid"] = process.pid
        (JOBS / f"{job_id}.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
        threading.Thread(target=_watch, args=(job, process, log), daemon=True).start()
    return job


# ---------------------------------------------------------------- chatbot (26/11/2026)

STATE_LISTS = {"countries": r"[A-Z]{2}", "scopes": "|".join(chatbot.SCOPE_VI), "dimensions": "|".join(map(re.escape, data.DIMENSIONS)),
               "themes": "|".join(k for k, _, _ in data.THEMES)}


def validate_state(state):
    """The browser sends back the filters of the previous answer. Only known keys and values reach the router, so text
    planted in the state cannot carry instructions (session poisoning, Day 24)."""
    if state is None:
        return None
    if not isinstance(state, dict) or set(state) - {"filters"} or not isinstance(state.get("filters", {}), dict):
        raise ValueError("Trạng thái hội thoại không hợp lệ.")
    f = state.get("filters") or {}
    if set(f) - {*STATE_LISTS, "period", "n_weeks", "date_from", "date_to"}:
        raise ValueError("Trạng thái hội thoại không hợp lệ.")
    for key, pattern in STATE_LISTS.items():
        value = f.get(key, [])
        if not isinstance(value, list) or len(value) > 80 or not all(isinstance(v, str) and re.fullmatch(pattern, v) for v in value):
            raise ValueError("Trạng thái hội thoại không hợp lệ.")
    if f.get("period", "all") not in chatbot.PERIODS or not isinstance(f.get("n_weeks", 0), int) or not all(
            v in ("", None) or (isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v)) for v in (f.get("date_from"), f.get("date_to"))):
        raise ValueError("Trạng thái hội thoại không hợp lệ.")
    return state


def chat(body, user):
    """One chatbot turn. The chatbot only reads: it never sends mail, starts a run or changes settings."""
    # 09/12/2026 (owner): Kite serves only the Jev version; a "variant" sent by an old page is ignored.
    message, item, state, variant = body.get("message"), body.get("item"), body.get("state"), chatbot.DEFAULT_VARIANT
    if not isinstance(message, str):
        raise ValueError("Câu hỏi không hợp lệ.")
    if item is not None and (not isinstance(item, str) or not re.fullmatch(r"[0-9a-f]{64}", item)):
        raise ValueError("Mã tin không hợp lệ.")
    item_week = body.get("item_week")
    if item_week is not None and (not isinstance(item_week, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", item_week)):
        raise ValueError("Kỳ của tin không hợp lệ.")
    state = validate_state(state)
    conversation, item_title = body.get("conversation"), body.get("item_title")
    if item_title is not None and (not isinstance(item_title, str) or len(item_title) > 400):
        raise ValueError("Tiêu đề tin không hợp lệ.")
    history_path = chat_history.account_path(user)
    history = ()
    if conversation is not None:
        state, history = chat_history.routing_context(conversation, history_path)
        if not history:
            raise FileNotFoundError(conversation)
    from luna import ModelError
    try:
        with telemetry.request_run("medireport-chat", variant=variant, followup=bool(history), item_question=bool(item)):
            selection = {"item_week": item_week} if item and item_week else {}
            answer = chatbot.Chatbot(variant).ask(message, item_id=item, state=state, history=history, **selection)
            telemetry.stage("Kết quả", cached=bool(answer.get("cached")), references=len(answer.get("refs") or []),
                            dropped=len(answer.get("dropped") or []), refused=bool(answer.get("refusal")),
                            estimated_usd=answer.get("cost_usd"))
    except ModelError as exc:
        raise chatbot.ChatError(f"Mô hình chưa trả lời được ({exc}). Thử lại sau ít phút.") from None
    # Saved after the answer, so a failed turn leaves no half conversation in the history.
    if answer.get("intent") not in ("item_question", "explain_rank"):
        item_title = None
    answer["conversation"] = chat_history.save_turn(conversation, message, answer, item_title=item_title,
                                                    variant=variant, path=history_path)
    return answer


def chat_history_change(body, user):
    """Delete one conversation ({"delete": id}) or all of them ({"clear": true}). The page asks the owner first."""
    history_path = chat_history.account_path(user)
    if body.get("clear") is True and set(body) == {"clear"}:
        return chat_history.clear(history_path)
    if set(body) == {"delete"}:
        return chat_history.delete_conversation(body["delete"], history_path)
    raise ValueError("Yêu cầu xoá không hợp lệ.")


def report_filters(args):
    filters = subscriptions.clean_filters(json.loads(args["filters"])) if "filters" in args else {}
    filters.update({field: [args[key]] for key, field in (
        ("dimension", "dimensions"), ("country", "country_names"), ("scope", "scopes"),
        ("scope_kind", "scope_kinds"), ("group", "source_groups"), ("theme", "themes")
    ) if key in args})
    if "q" in args:
        filters["text_query"] = args["q"]
    if "flag" in args:
        filters["require_check"] = True
    return filters


def filtered_report(args):
    bundle = data.bundle(args["week"])
    filters = report_filters(args)
    if not filters:
        return bundle
    return dict(bundle, matched_ids=[s["id"] for s in bundle["stories"] if matches(s, filters)])


def report_list(args):
    weeks = list(dict.fromkeys(filter(None, args.get("weeks", "").split(","))))
    bundles = [data.dashboard_bundle(week) for week in weeks]
    result = dict(weeks=[bundle["meta"] for bundle in bundles])
    tab = args.get("tab", "list")
    if tab != "list" and len(bundles) == 1:
        bundle = bundles[0]
        if args.get("country"):
            result["countries"] = {story["country"]: story["country_code"] for story in bundle["stories"]
                                   if story["country"] == args["country"]}
        if tab == "compare":
            result["compare"] = bundle["compare"]
            ids = {row["id"] for ranking in bundle["compare"].values() for row in ranking}
            result["story_ids"] = [story["id"] for story in bundle["stories"] if story["id"] in ids]
        elif tab == "email":
            counts = {}
            for story in bundle["stories"]:
                scope = story.get("scope_kind") or "Chưa rõ"
                counts[scope] = counts.get(scope, 0) + 1
            result["scope_counts"] = counts
        return result

    filters = report_filters(args)
    analysis_weeks = {week for week, bundle in zip(weeks, bundles) if bundle["meta"].get("analysis")}
    all_stories = [(week, story) for week, bundle in zip(weeks, bundles) for story in bundle["stories"]]
    matched = [(week, story) for week, story in all_stories if not filters or matches(story, filters)]
    page = data.page_rows(matched, args.get("page"), 25)
    fields = ("id", "rank", "title", "summary", "review_pending_summary", "check",
              "country", "dimension", "scopes", "score", "url")
    return dict(result, **{
        **page,
        "rows": [dict({key: story.get(key) for key in fields}, week=week, analysis=week in analysis_weeks)
                 for week, story in page["rows"]],
        "total": len(all_stories),
        "dimensions": sorted({s["dimension"] for _, s in all_stories if s["dimension"]}),
        "groups": sorted({group for _, s in all_stories for group in s["groups"]}),
        "countries": {s["country"]: s["country_code"] for _, s in all_stories if s["country"]},
    })


def watch_change(body):
    """Mục Theo dõi: lưu, xoá, bật/tắt đối tượng; kiểm lại một link (chỉ admin; nhân viên chỉ xem)."""
    action = body.get("action")
    if action == "save":
        return watchlist.save_target(body.get("target") or {})
    if action == "delete":
        watchlist.delete_target(str(body.get("id") or ""))
        return {"ok": True}
    if action == "toggle":
        watchlist.set_active(str(body.get("id") or ""), body.get("active"))
        return watchlist.overview()
    if action == "check":
        return watchlist.check_link(str(body.get("link") or ""))
    raise ValueError("Thao tác không hợp lệ.")


def report_story(args):
    bundle = data.dashboard_bundle(args["week"], analysis=args.get("analysis") == "1")
    matches = (story for story in bundle["stories"] if story["id"] == args["id"])
    story = next(matches, None)
    if story is None:
        raise FileNotFoundError("Tin không tồn tại.")
    return story


def pipeline_guide_html(markdown):
    """Read the Pipeline section of the shared presentation guide.

    08/12/2026: the guide became slides, so the heading reads "#### Slide 04 · Pipeline ..." and the section ends at the
    next heading of any level; <details> wrappers are dropped and their <summary> becomes a subheading."""
    found = re.search(r"^#### (?:Slide \d+ · )?Pipeline\b.*$", markdown, re.M)
    if not found:
        raise FileNotFoundError("Pipeline")
    section = re.split(r"^#{2,4} ", markdown[found.end():], maxsplit=1, flags=re.M)[0]
    section = re.sub(r"^</?details>[ \t]*$", "", section, flags=re.M)
    section = re.sub(r"^<summary>(.*)</summary>[ \t]*$", r"##### \1", section, flags=re.M)
    body = []
    for block in section.strip().split("\n\n"):
        block = block.strip()
        if block.startswith("##### "):
            body.append(f"<h2>{escape(block[6:])}</h2>")
        elif block.strip():
            paragraph = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", escape(block))
            body.append(f"<p>{paragraph}</p>")
    return (
        '<!doctype html><html lang="vi"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>Hướng dẫn Pipeline · MediReport</title>'
        '<style>body{font:1rem/1.65 system-ui,sans-serif;margin:2rem auto;padding:0 1rem;max-width:72ch;'
        'background:#f6faf9;color:#193333} h2{font-size:1.2rem;margin:1.7em 0 .35em} p{margin:.5em 0 1em}'
        'a{color:#006666} @media(prefers-color-scheme:dark){body{background:#162328;color:#e0edeb}a{color:#9be0cf}}</style>'
        '<main><h1>Hướng dẫn Pipeline</h1>' + "".join(body) +
        '<p><a href="/pipeline-guide.md">Tải toàn bộ nội dung trình bày (.md)</a></p></main></html>'
    )


# ---------------------------------------------------------------- HTTP

def asset_response(path, args):
    root = ROOT / "dashboard"
    body = (root / ASSETS[path][0]).read_bytes()
    if path == "/":
        for url in VERSIONED_ASSETS:
            version = hashlib.sha256((root / ASSETS[url][0]).read_bytes()).hexdigest()[:16]
            body = body.replace(f'"{url}"'.encode(), f'"{url}?v={version}"'.encode())
    elif path in VERSIONED_ASSETS and args.get("v") == hashlib.sha256(body).hexdigest()[:16]:
        return body, "public, max-age=31536000, immutable"
    return body, "no-store"


RISE_PREFIX = "Tỷ trọng tăng nhiều nhất so với"


PIPELINE_TTL = 300


def pipeline_page(week, compact):
    """09/12/2026 (UX review 24): /api/pipeline took 4.5 s on every visit. Keep the result per week for 5 minutes or
    until a manifest changes; a stale result is served at once and rebuilt in the background."""
    import time
    stamp = (data._mtime(*(data.ROOT / w["folder"] / "manifest.json" for w in data.weeks())), int(time.time() // PIPELINE_TTL))
    return data._memo_stale(("pipeline_page", week, compact), stamp, lambda: data.pipeline(week, compact=compact))


def trends_page(week):
    """Nhận định của trang Xu hướng so với cùng mốc của bảng và biểu đồ (các tuần có dữ liệu trước đó gộp lại),
    không so với một tuần liền trước như trang Tổng quan (03/12/2026)."""
    trends = data.trends(week)
    findings = data.overview(f"week:{trends['week']}")["findings"]
    at = next((i for i, f in enumerate(findings) if f["text"].startswith(RISE_PREFIX)), None)
    findings = [f for f in findings if not f["text"].startswith(RISE_PREFIX)]
    top = next(iter(trends.get("rising_countries") or []), None)
    n, nb = trends.get("stories"), trends.get("base_stories")
    if top and nb and top["delta"] >= 3:
        k = len(trends["base_weeks"])
        rise = dict(text=f"{RISE_PREFIX} {k} tuần có dữ liệu trước đó: {top['name']}, từ "
                         f"{round(100 * top['base_count'] / nb)}% ({top['base_count']}/{nb} tin) lên "
                         f"{round(100 * top['count'] / n)}% ({top['count']}/{n} tin).",
                    filter=dict(country=top["name"]),
                    note=f"So với {k} tuần có dữ liệu trước đó gộp lại, cùng mốc với bảng chủ đề; so theo tỷ trọng vì số tin mỗi kỳ khác nhau")
        findings.insert(at if at is not None else len(findings), rise)
    return {**trends, "findings": findings}


class Dashboard(BaseHTTPRequestHandler):
    server_version = "MediReportDashboard/2"

    def log_message(self, *args):
        return

    def respond(self, body, mime, filename=None, status=200, headers=(), cache_control="no-store"):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://lh3.googleusercontent.com; "
                                                    "object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, value, status=200, headers=()):
        body = json.dumps(value, ensure_ascii=False, default=str).encode()
        if len(body) >= 1024:
            headers = (*headers, ("Vary", "Accept-Encoding"))
            encodings = {}
            for entry in getattr(self, "headers", {}).get("Accept-Encoding", "").split(","):
                encoding, _, weight = entry.partition(";")
                try:
                    encodings[encoding.strip().lower()] = float(weight.split("=", 1)[1]) if weight else 1
                except (ValueError, IndexError):
                    continue
            if encodings.get("gzip", encodings.get("*", 0)) > 0:
                body = gzip.compress(body, compresslevel=3, mtime=0)
                headers = (*headers, ("Content-Encoding", "gzip"))
        self.respond(body, "application/json; charset=utf-8", status=status, headers=headers)

    def redirect(self, location, headers=()):
        self.respond(b"", "text/plain; charset=utf-8", status=303, headers=[("Location", location), *headers])

    def session_token(self):
        return auth.token_from(self.headers.get("Cookie"))

    def user(self):
        return auth.current_user(self.session_token())

    def guard(self, path, page=None):
        """Sends 401/403 and returns None when the request may not go on; returns the user otherwise."""
        user = self.user()
        if not user:
            self.send_json({"error": "Phiên đăng nhập đã hết. Đăng nhập lại.", "login": True}, status=401)
            return None
        if not auth.can(user, path) or (user["role"] == "staff" and page in auth.STAFF_BLOCKED_PAGES):
            self.send_json({"error": "Tài khoản của bạn không có quyền dùng chức năng này."}, status=403)
            return None
        return user

    def is_local_host(self):
        return self.headers.get("Host") in {f"{h}:{self.server.server_port}" for h in ("127.0.0.1", "localhost")}

    def do_GET(self):
        if not self.is_local_host():
            self.send_error(403)
            return
        request = urlsplit(self.path)
        args = {k: v[0] for k, v in parse_qs(request.query).items()}
        routes = {
            "/api/periods": data.periods,
            "/api/overview": lambda: data.overview(args.get("period")),
            "/api/report": lambda: filtered_report(args),
            "/api/report-list": lambda: report_list(args),
            "/api/report-story": lambda: report_story(args),
            "/api/scope-review": lambda: scope_review_queue.view(args.get("week")),
            "/api/story-review": lambda: story_review.view(args),
            "/api/story-review/detail": lambda: story_review.detail(args.get("week"), args.get("id")),
            "/api/email": lambda: data.email_preview(args["week"], analysis=args.get("analysis") == "1",
                                                     reviewed=args.get("reviewed") == "1"),
            "/api/sources": data.sources_view,
            "/api/articles": lambda: data.article_page(args) if args.get("paged") == "1" else data.articles(),
            "/api/recipients": data.recipients_view,
            "/api/blocklist": url_blocklist.view,
            "/api/schedules": data.schedules,
            "/api/runs": lambda: data.run_history_view(args.get("week"), args.get("started"), all_weeks=args.get("scope") == "all"),
            "/api/jobs": lambda: dict(jobs_view(), custom=custom_reports()),
            "/api/send-preview": lambda: send_preview(args),
            "/api/pipeline": lambda: pipeline_page(args.get("week"), args.get("compact") == "1"),
            "/api/trends": lambda: trends_page(args.get("week")),
            "/api/country-trends": lambda: data.country_trends(args.get("country")),
            "/api/profile": lambda: data.country_profile(args["country"]),
            "/api/bottlenecks": lambda: data.bottlenecks(args.get("page", "overview"), args.get("week")),
            "/api/subscriptions": lambda: subscriptions.list_view(user, args.get("owner")),
            "/api/subscriptions/runs": lambda: subscriptions.history(user, args["id"]),
            "/api/subscriptions/notifications": lambda: subscriptions.notifications(user),
            "/api/watch": watchlist.overview,
            "/api/watch/target": lambda: watchlist.target(args["id"]),
        }
        try:
            if request.path in ASSETS:
                body, cache_control = asset_response(request.path, args)
                self.respond(body, ASSETS[request.path][1], cache_control=cache_control)
                return
            if request.path == "/auth/google":
                try:
                    self.redirect(auth.google_start(self.server.server_port))
                except auth.AuthError:
                    self.redirect("/#/login?e=config")
                return
            if request.path == "/auth/google/callback":
                self.google_callback(args)
                return
            if request.path == "/api/me":
                user = self.user()
                self.send_json({"user": auth.public_user(user)} if user else {"error": "Chưa đăng nhập.", "login": True},
                               status=200 if user else 401)
                return
            user = self.guard(request.path, args.get("page"))
            if not user:
                return
            if request.path == "/api/scope-review" and user["role"] != "admin":
                raise PermissionError("Chỉ quản trị viên được rà phạm vi.")
            if request.path == "/api/chat-history":
                history_path = chat_history.account_path(user)
                result = (chat_history.get_conversation(args["id"], history_path) if "id" in args
                          else chat_history.list_conversations(history_path))
                self.send_json(result)
            elif request.path in routes:
                self.send_json(routes[request.path]())
            elif request.path == "/pipeline-guide":
                guide = pipeline_guide_html(PRESENTATION_MD.read_text(encoding="utf-8"))
                self.respond(guide.encode("utf-8"), "text/html; charset=utf-8")
            elif request.path == "/pipeline-guide.md":
                self.respond(PRESENTATION_MD.read_bytes(), "text/plain; charset=utf-8",
                             "MediReport BC53 - Noi dung trinh bay.md")
            elif request.path == "/api/watch/template":
                self.respond(watchlist.template(), ARTIFACTS["BC53.xlsx"], "MediReport-theo-doi-mau.xlsx")
            elif request.path == "/api/subscriptions/export":
                payload = subscriptions.export_run(user, args["id"], args["week"])
                self.respond(payload, ARTIFACTS["BC53.xlsx"], f"MediReport-lich-{args['week']}.xlsx")
            elif request.path == "/chat-download":
                filename = args.get("file", "")
                if not chat_history.owns_export(filename, chat_history.account_path(user)):
                    raise FileNotFoundError(filename)
                path = chatbot.export_path(filename)
                payload = path.read_bytes()
                filename = chatbot.export_download_name(path.name, payload)
                self.respond(payload, ARTIFACTS["BC53.xlsx"],
                             headers=[("Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename, safe=""))])
            elif request.path == "/download":
                week = args.get("week", "")
                folder, _ = data.week_folder(week)
                name = args.get("file")
                if name not in ARTIFACTS:
                    raise FileNotFoundError(name)
                suffix = ""
                analysis = args.get("analysis") == "1"
                if analysis:
                    folder = data.analysis_week_folder(week)
                    if folder is None:
                        raise FileNotFoundError("Bản phân tích không tồn tại.")
                    suffix = "-phan-tich"
                payload = data.reviewed_download(week, name, analysis=analysis) if args.get("reviewed") == "1" else None
                if payload is not None:
                    suffix = "-da-duyet"
                else:
                    payload = report_email.read(folder) if name == "BC53.eml" else (folder / name).read_bytes()
                self.respond(payload, ARTIFACTS[name], f"MediReport-{week}{suffix}{Path(name).suffix}")
            else:
                self.send_error(404)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return
        except PermissionError as exc:
            self.send_json({"error": str(exc)}, status=403)
        except (FileNotFoundError, KeyError):
            self.send_json({"error": "Không tìm thấy dữ liệu."}, status=404)
        except story_review.Conflict as exc:
            self.send_json({"error": str(exc)}, status=409)
        except ValueError:
            self.send_json({"error": "Tham số không hợp lệ."}, status=400)
        except (OSError, store.DatabaseError) as exc:
            self.send_json({"error": f"Lỗi đọc dữ liệu: {type(exc).__name__}"}, status=500)

    def google_callback(self, args):
        if args.get("error"):
            self.redirect("/#/login?e=cancelled")
            return
        try:
            user = auth.google_finish(args.get("state"), args.get("code"), self.server.server_port)
        except auth.AuthError as exc:
            code = "notallowed" if "Accounts" in str(exc) else "expired" if "hết hạn" in str(exc) else "failed"
            self.redirect(f"/#/login?e={code}")
            return
        self.redirect("/#/overview", headers=[("Set-Cookie", auth.cookie_header(auth.create_session(user)))])

    def do_POST(self):
        if self.path not in {"/api/recipients", "/api/recipients/import", "/api/blocklist", "/api/blocklist/import", "/api/jobs", "/api/profile", "/api/chat", "/api/chat-history",
                             "/api/login", "/api/logout", "/api/schedules/change", "/api/subscriptions", "/api/scope-review",
                             "/api/subscriptions/preview", "/api/subscriptions/test", "/api/email",
                             "/api/watch", "/api/watch/import", "/api/story-review"}:
            self.send_error(404)
            return
        host = self.headers.get("Host")
        importing = self.path in {"/api/blocklist/import", "/api/recipients/import", "/api/watch/import"}
        content_type = url_blocklist.EXCEL_TYPE if importing else "application/json"
        if (not self.is_local_host() or self.headers.get("Origin") != f"http://{host}"
                or self.headers.get_content_type() != content_type):
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if importing:
                if not self.guard(self.path):
                    return
                if not 0 < length <= url_blocklist.MAX_EXCEL_BYTES:
                    raise ValueError("Hãy chọn một tệp Excel .xlsx, dung lượng tối đa 5 MB.")
                payload = self.rfile.read(length)
                if self.path == "/api/watch/import":
                    self.send_json(dict(watchlist.import_excel(payload), view=watchlist.overview()))
                elif self.path == "/api/recipients/import":
                    result = import_recipients(excel_emails(payload))
                    self.send_json(dict(data.recipients_view(), **result))
                else:
                    self.send_json(url_blocklist.change(url_blocklist.excel_entries(payload)))
                return
            max_length = {"/api/blocklist": 16_384, "/api/watch": 16_384, "/api/story-review": 16_384,
                          "/api/email": report_email.MAX_REQUEST}.get(self.path, 4096)
            if not 0 < length <= max_length:
                raise ValueError("Dữ liệu yêu cầu không hợp lệ.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Dữ liệu yêu cầu không hợp lệ.")
            if self.path == "/api/login":
                try:
                    user = auth.check_admin(body.get("username"), body.get("password"), self.client_address[0])
                except auth.AuthError as exc:
                    self.send_json({"error": str(exc)}, status=401)
                    return
                token = auth.create_session(user)
                self.send_json({"user": auth.public_user(user)}, headers=[("Set-Cookie", auth.cookie_header(token))])
                return
            if self.path == "/api/logout":
                auth.end_session(self.session_token())
                self.send_json({"ok": True}, headers=[("Set-Cookie", auth.cookie_header("", max_age=0))])
                return
            user = self.guard(self.path)
            if not user:
                return
            if self.path == "/api/story-review":
                self.send_json(story_review.save(body, user))
                return
            if self.path == "/api/scope-review":
                if user["role"] != "admin":
                    raise PermissionError("Chỉ quản trị viên được rà phạm vi.")
                self.send_json(scope_review_queue.save(body.get("week"), body.get("ids"), body.get("decision")))
                return
            if self.path == "/api/email":
                if user["role"] != "admin":
                    raise PermissionError("Chỉ quản trị viên được chỉnh sửa email báo cáo.")
                self.send_json(data.save_email(body.get("week"), body.get("subject"), body.get("body"), body.get("revision")))
                return
            if self.path == "/api/watch":
                if user["role"] != "admin":
                    raise PermissionError("Chỉ quản trị viên được sửa danh sách theo dõi.")
                self.send_json(watch_change(body))
                return
            if self.path == "/api/blocklist":
                action = body.get("action")
                if action not in ("add", "remove"):
                    raise ValueError("Thao tác không hợp lệ.")
                entry = url_blocklist.normalize(body.get("url"))
                self.send_json(url_blocklist.change([entry], remove=action == "remove"))
                return
            if self.path == "/api/subscriptions":
                self.send_json(subscriptions.change(user, body))
                return
            if self.path == "/api/subscriptions/preview":
                self.send_json(subscriptions.preview(body))
                return
            if self.path == "/api/subscriptions/test":
                if body.get("confirmed") is not True:
                    raise ValueError("Xác nhận trước khi gửi email thử.")
                with telemetry.request_run("medireport-watchlist-test"):
                    result = subscriptions.send_test(user, body.get("id"))
                self.send_json(result)
                return
            if self.path == "/api/schedules/change":
                if os.name != "nt":
                    raise ValueError("Lịch trên máy chủ này được quản lý bằng systemd.")
                self.send_json(schedule_admin.change(body))
                return
            if self.path == "/api/jobs":
                self.send_json(launch_job(body), status=202)
                return
            if self.path == "/api/chat":
                self.send_json(chat(body, user))
                return
            if self.path == "/api/chat-history":
                self.send_json(chat_history_change(body, user))
                return
            if self.path == "/api/profile":
                if user["role"] != "admin":
                    raise PermissionError("Chỉ quản trị viên được biên tập hồ sơ quốc gia.")
                country = body.get("country")
                if not isinstance(country, str) or not country.strip():
                    raise ValueError("Thiếu tên quốc gia.")
                self.send_json(data.build_country_profile(country, review=body.get("review")))
                return
            email = body.get("email")
            enabled, remove, add = body.get("enabled"), body.get("remove") is True, body.get("add") is True
            if (not isinstance(email, str) or parseaddr(email)[1] != email or not email.endswith("@gmail.com")
                    or email.count("@") != 1 or (add and remove) or (not add and not remove and type(enabled) is not bool)):
                raise ValueError("Địa chỉ phải là một tài khoản @gmail.com hợp lệ.")
            recipient_settings(email=email, enabled=enabled, remove=remove, add=add)
            self.send_json(data.recipients_view())
        except (report_email.EmailEditConflict, story_review.Conflict) as exc:
            self.send_json({"error": str(exc)}, status=409)
        except ValueError as exc:
            self.send_json({"error": str(exc) or "Dữ liệu yêu cầu không hợp lệ."}, status=400)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            return
        except chatbot.ChatError as exc:
            self.send_json({"error": str(exc)}, status=400)
        except PermissionError as exc:
            self.send_json({"error": str(exc)}, status=403)
        except FileNotFoundError:
            message = "Không tìm thấy dữ liệu."
            if self.path == "/api/chat-history":
                message = "Không tìm thấy hội thoại này (có thể đã bị xoá)."
            elif self.path.startswith("/api/watch"):
                message = "Không tìm thấy đối tượng hoặc link này (có thể đã bị xoá)."
            elif self.path.startswith("/api/subscriptions"):
                message = "Không tìm thấy lịch riêng."
            self.send_json({"error": message}, status=404)
        except (OSError, store.DatabaseError):
            self.send_json({"error": "Không ghi được dữ liệu."}, status=500)
        except Exception as exc:  # noqa: BLE001 - model errors reach the page as a message
            self.send_json({"error": f"Không tạo được hồ sơ: {type(exc).__name__}"}, status=502)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8768)
    args = parser.parse_args()
    def warm_costs():  # Apify usage takes seconds to read; keep it fresh so the Sources page never waits on it
        import time
        while True:
            try:
                data.apify_accounts()
            except Exception:  # noqa: BLE001 - the page reports the error itself
                pass
            for page in ("overview", "trends", "report"):  # bell of these pages takes 2–5 s when cold (08/12/2026)
                try:
                    data.bottlenecks(page)
                except Exception:  # noqa: BLE001 - the bell reports its own error
                    pass
            time.sleep(300)
    threading.Thread(target=warm_costs, daemon=True).start()
    with ThreadingHTTPServer(("127.0.0.1", args.port), Dashboard) as server:
        print(f"MediReport dashboard: http://localhost:{server.server_port}", flush=True)
        server.serve_forever()
