from concurrent.futures import ThreadPoolExecutor
import json
from contextlib import closing
from datetime import date, datetime, timedelta

import pytest

import subscriptions as sub
from filters import matches

STAFF = {"role": "staff", "email": "reader@gmail.com"}
ADMIN = {"role": "admin", "email": "admin"}
OTHER = {"role": "staff", "email": "other@gmail.com"}
CREATED = datetime.fromisoformat("2026-11-26T12:00:00+07:00")
DUE = datetime.fromisoformat("2026-11-30T11:30:00+07:00")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(sub, "DATABASE", tmp_path / "subscriptions.sqlite3")
    monkeypatch.setattr(sub.watchlist, "DATABASE", tmp_path / "watch.sqlite3")
    monkeypatch.setattr(sub, "enabled_recipients", lambda: {STAFF["email"], OTHER["email"]})


def plain(message):
    return message.get_body(preferencelist=("plain",)).get_content()


def create(name="Lịch ở cữ", user=STAFF, **fields):
    return sub.change(user, {"action": "create", "name": name, **fields}, now=CREATED)


def test_default_empty_and_atomic_limit():
    def attempt(i):
        try:
            return create(f"Lịch {i}")
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=5) as pool:
        items = [s for s in pool.map(attempt, range(5)) if s]
    assert len(items) == 3
    assert all(s["send_empty"] for s in items)


def test_staff_cannot_manage_other_recipient():
    item = create(user=ADMIN, owner_email=OTHER["email"])
    assert sub.list_view(STAFF)["subscriptions"] == []
    with pytest.raises(PermissionError):
        sub.change(STAFF, {"action": "toggle", "id": item["id"], "active": False})
    with pytest.raises(PermissionError):
        sub.history(STAFF, item["id"])
    with pytest.raises(PermissionError):
        create(owner_email=OTHER["email"])
    assert sub.history(ADMIN, item["id"]) == []


def test_filters_combine_and_normalize():
    story = {"scopes": ["Ở cữ", "Chăm sóc sau sinh"], "groups": ["Mạng xã hội & cộng đồng"],
             "platforms": ["YouTube", "X"], "title": "Dịch vụ ở cữ", "summary": "月子中心",
             "evidence": {"original_title": "New postpartum center", "usefulness": 2.4}}
    constraints = {"scopes": ["Ở cữ"], "source_groups": ["Mạng xã hội & cộng đồng"],
                   "platforms": ["TikTok", "YouTube"], "keywords": ["ở CỮ", "月子中心"], "min_level": 2}
    assert matches(story, constraints)
    assert not matches(story, {**constraints, "platforms": ["TikTok"]})
    assert not matches(story, {**constraints, "min_level": 3})


def test_dispatch_waits_for_report_and_sends_empty_once(monkeypatch):
    first = create("Lịch một")
    second = create("Lịch hai")
    sent = []
    monkeypatch.setattr(sub, "report_rows", lambda week: None)
    sub.dispatch(DUE, send=lambda *args: sent.append(args))
    assert sent == []
    assert sub.history(STAFF, first["id"]) == []

    def report(week):
        assert week == date(2026, 11, 23)
        return []

    def send(*args):
        sent.append(args)
        return "sent"

    monkeypatch.setattr(sub, "report_rows", report)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: sub.dispatch(DUE, send=send), range(2)))
    assert len(sent) == 1
    assert sent[0][1] == STAFF["email"]
    assert "Không có tin mới" in plain(sent[0][2])
    for item in (first, second):
        assert sub.history(STAFF, item["id"])[0]["status"] == "sent"


def test_watch_digest_waits_for_screened_report_without_needing_weekly_report(tmp_path, monkeypatch):
    import watch_report
    import watchlist

    run_id = "d" * 32
    due = datetime.fromisoformat("2026-11-30T06:30:00+07:00")
    started = (due - timedelta(minutes=30)).isoformat()
    target = watchlist.save_target({"name": "Đơn vị thử", "links": ["https://example.test/"]})
    filters = {"watch": [target["id"]], "watch_only": True}
    schedule = create("Chỉ theo dõi", weekday=0, time="06:30", filters=filters, send_empty=False)
    monkeypatch.setattr(watch_report, "REPORTS", tmp_path / "watch-reports")

    def no_report_needed(_):
        pytest.fail("Watch-only schedules must not read the weekly report")

    monkeypatch.setattr(sub, "report_rows", no_report_needed)
    with closing(watchlist.connect()) as db, db:
        db.execute("INSERT INTO watch_runs VALUES (?, ?, NULL, 'running', '{}')", (run_id, started))
        for eid, title in (("keep", "Bài thô trong phạm vi"), ("drop", "Hội thảo nhi khoa bị loại")):
            db.execute(f"INSERT INTO watch_events ({watchlist.EVENT_COLUMNS}) "
                       f"VALUES (?, ?, ?, 'post_new', ?, '', '', ?, ?, ?, {watchlist.NEXT_SEQ})",
                       (eid, target["id"], target["links"][0]["id"], title,
                        f"https://example.test/{eid}", started, run_id))
    sent = []
    def send(*args):
        sent.append(args[-1])
        return "sent"
    sub.dispatch(due, send=send)
    with closing(watchlist.connect()) as db, db:
        db.execute("UPDATE watch_runs SET finished_at=?, status='ok' WHERE id=?", (due.isoformat(), run_id))
    sub.dispatch(due + timedelta(minutes=5), send=send)
    assert not sent and sub.history(STAFF, schedule["id"]) == []
    folder = watch_report.report_path(run_id)
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({
        "run_id": run_id, "official_ranking": "SJF",
        "digest_stories": [{
            "item_id": "ranked", "title": "Dịch vụ chăm sóc mẹ sau sinh", "summary": "Tóm tắt đã kiểm chứng",
            "url": "https://example.test/keep", "origins": [{
                "id": "keep", "target_id": target["id"], "target_name": "Đơn vị thử",
                "kind": "post_new", "before": "", "after": "", "detected_at": started,
            }],
        }],
    }), encoding="utf-8")
    for elapsed in (15, 30):
        sub.dispatch(due + timedelta(minutes=elapsed), send=send)
    assert len(sent) == 1
    body = plain(sent[0])
    assert "Tóm tắt đã kiểm chứng" in body
    assert "Hội thảo nhi khoa bị loại" not in body and "Bài thô trong phạm vi" not in body
    assert sub.history(STAFF, schedule["id"])[0]["status"] == "sent"
    assert sub.history(STAFF, schedule["id"])[0]["watch_count"] == 1
    assert sub.preview({"filters": filters})["week"] == "2026-11-23"


def test_watch_digest_when_monday_scan_never_finishes_is_not_an_empty_send(monkeypatch):
    target = sub.watchlist.save_target({"name": "Đơn vị thử"})
    schedule = create("Chỉ Theo dõi", weekday=0, time="05:30",
                      filters={"watch": [target["id"]], "watch_only": True}, send_empty=True)
    def unexpected(*args):
        pytest.fail("A missing Watch report must not be sent as an empty digest")
    monkeypatch.setattr(sub, "report_rows", unexpected)
    sub.dispatch(datetime.fromisoformat("2026-11-30T05:30:00+07:00"), send=unexpected)
    assert sub.history(STAFF, schedule["id"]) == []
    sub.dispatch(datetime.fromisoformat("2026-11-30T09:00:00+07:00"), send=unexpected)
    [run] = sub.history(STAFF, schedule["id"])
    assert run["status"] == "watch_unavailable"


def test_mixed_digest_waits_for_weekly_and_retries_with_frozen_watch_items(monkeypatch):
    target = sub.watchlist.save_target({"name": "Đơn vị thử"})
    schedule = create("Tin tuần và Theo dõi", filters={"watch": [target["id"]]}, send_empty=True)
    event = dict(target_name="Đơn vị thử", title="Đã sàng lọc", summary="", label="Bài đăng mới",
                 url="https://example.test/approved")
    monkeypatch.setattr(sub.watch_report, "digest_for_week", lambda *args, **kwargs: ("ready", [event]))
    monkeypatch.setattr(sub, "report_rows", lambda _: None)
    sent = []
    def attempt(*args):
        sent.append(plain(args[-1]))
        return "failed" if len(sent) == 1 else "sent"

    sub.dispatch(DUE, send=attempt)
    assert not sent and sub.history(STAFF, schedule["id"]) == []
    monkeypatch.setattr(sub, "report_rows", lambda _: [])
    sub.dispatch(DUE + timedelta(minutes=15), send=attempt)
    assert sub.history(STAFF, schedule["id"])[0]["status"] == "retry"
    monkeypatch.setattr(sub.watch_report, "digest_for_week", lambda *args, **kwargs: ("ready", []))
    sub.dispatch(DUE + timedelta(minutes=30), send=attempt)
    sub.dispatch(DUE + timedelta(minutes=45), send=attempt)
    assert len(sent) == 2 and sent[0] == sent[1] and "Đã sàng lọc" in sent[1]
    assert sub.history(STAFF, schedule["id"])[0]["status"] == "sent"


def test_legacy_queued_watch_digest_drops_raw_only_batch(monkeypatch):
    target = sub.watchlist.save_target({"name": "Đơn vị thử"})
    schedule = create("Theo dõi từ bản cũ", filters={"watch": [target["id"]], "watch_only": True}, send_empty=False)
    with closing(sub.connect()) as db, db:
        db.execute("INSERT INTO digest_batches VALUES ('legacy', ?, 'pending', NULL)", (STAFF["email"],))
        db.execute("INSERT INTO subscription_runs VALUES (?, '2026-11-23', 0, '[]', 'pending', 'legacy', NULL)",
                   (schedule["id"],))
    monkeypatch.setattr(sub.watch_report, "digest_for_week", lambda *args, **kwargs: ("ready", []))
    def unexpected(*args):
        pytest.fail("A batch created from rejected Watch items must not be sent")
    sub.dispatch(DUE, send=unexpected)
    assert sub.history(STAFF, schedule["id"])[0]["status"] == "empty"


def test_same_member_not_sent_again_even_if_lead_changes(monkeypatch):
    item = create(send_empty=False)
    sent = []

    def report(week):
        lead = str(week)
        return [{"id": lead, "member_ids": [lead, "same-member"], "title": "Một tin", "summary": "Tóm tắt"}]

    def send(*args):
        sent.append(args)
        return "sent"

    monkeypatch.setattr(sub, "report_rows", report)
    sub.dispatch(DUE, send=send)
    sub.dispatch(datetime.fromisoformat("2026-12-07T11:30:00+07:00"), send=send)
    assert len(sent) == 1
    assert [run["status"] for run in sub.history(STAFF, item["id"])] == ["empty", "sent"]


def test_disabled_gmail_pauses_dispatch(monkeypatch):
    item = create()
    monkeypatch.setattr(sub, "report_rows", lambda week: [])
    monkeypatch.setattr(sub, "enabled_recipients", set)
    sub.dispatch(DUE, send=lambda *args: pytest.fail("Disabled recipient"))
    assert sub.history(ADMIN, item["id"]) == []


def test_unknown_delivery_is_not_retried(monkeypatch):
    item = create()
    sent = []
    monkeypatch.setattr(sub, "report_rows", lambda week: [])

    def send(*args):
        sent.append(args)
        return "unknown"

    sub.dispatch(DUE, send=send)
    sub.dispatch(DUE, send=send)
    assert len(sent) == 1
    assert sub.history(STAFF, item["id"])[0]["status"] == "unknown"




def test_http_guards_other_schedule_and_allows_preview(monkeypatch):
    from email.message import Message
    from io import BytesIO
    from types import SimpleNamespace
    import json

    from dashboard_server import Dashboard

    item = create(user=ADMIN, owner_email=OTHER["email"])
    monkeypatch.setattr(sub, "report_rows", lambda week: [])

    def send_request(path, body=None):
        h = object.__new__(Dashboard)
        h.path = path
        h.headers = Message()
        h.headers["Host"] = "localhost:8768"
        h.server = SimpleNamespace(server_port=8768)
        h.guard = lambda *args: STAFF
        captured = []
        h.send_json = lambda payload, status=200: captured.append((status, payload))
        h.send_error = lambda status: captured.append((status, {}))
        if body is None:
            h.do_GET()
        else:
            encoded = json.dumps(body).encode()
            h.rfile = BytesIO(encoded)
            h.headers["Origin"] = "http://localhost:8768"
            h.headers["Content-Type"] = "application/json"
            h.headers["Content-Length"] = str(len(encoded))
            h.do_POST()
        return captured[0]

    assert send_request(f"/api/subscriptions/runs?id={item['id']}")[0] == 403
    assert send_request("/api/subscriptions", {"action": "toggle", "id": item["id"], "active": False})[0] == 403
    assert send_request("/api/subscriptions/preview", {"week": "2026-11-23"}) == (
        200, {"week": "2026-11-23", "available": True, "matched": 0, "stories": [], "watch": 0, "watch_events": []})



def test_targeted_transport_sends_only_to_owner_without_publishing(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from email.message import EmailMessage
    import delivery
    import report_operations as ops

    monkeypatch.setattr(delivery, "DATABASE", tmp_path / "delivery.sqlite3")
    delivery.recipient_settings(email=STAFF["email"], add=True)
    delivery.recipient_settings(email=OTHER["email"], add=True)
    monkeypatch.setattr(ops, "mail_ready", lambda: True)
    monkeypatch.setattr(ops, "sender_address", lambda: "sender@gmail.com")
    received = []

    class FakeGmail:
        def send_message(self, message):
            received.append(str(message["To"]))

    @contextmanager
    def fake_connection():
        yield FakeGmail()

    monkeypatch.setattr(ops, "mail_connection", fake_connection)
    message = EmailMessage()
    message["Subject"] = "Lịch riêng"
    message.set_content("Một tin")
    assert sub.send_mail("digest-test-weekly-case", STAFF["email"], message) == "sent"
    assert sub.send_mail("digest-test-weekly-case", STAFF["email"], message) == "sent"
    assert received == [STAFF["email"]]
    from contextlib import closing
    with closing(delivery.connect(delivery.DATABASE)) as db:
        assert db.execute("SELECT COUNT(*) FROM published_items").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM published_weeks").fetchone()[0] == 0


def test_dispatch_retries_known_failure_and_caps_sends_per_day(monkeypatch):
    monkeypatch.setattr(sub, "report_rows", lambda week: [])
    ids = [create(f"Lịch {i}", time=clock)["id"] for i, clock in enumerate(("08:00", "08:30", "09:00"))]
    attempts = []

    def send(*args):
        attempts.append(args)
        return "failed" if len(attempts) == 1 else "sent"

    sub.dispatch(DUE, send=send)
    assert [sub.history(STAFF, item)[0]["status"] for item in ids] == ["retry", "sent", "sent"]
    sub.dispatch(DUE, send=send)
    assert len(attempts) == 3
    next_day = datetime.fromisoformat("2026-12-01T11:30:00+07:00")
    sub.dispatch(next_day, send=send)
    assert len(attempts) == 4
    assert sub.history(STAFF, ids[0])[0]["status"] == "sent"


def test_retry_history_matches_the_reviewed_email(monkeypatch):
    schedule = create()
    story = {"id": "monaco", "title": "Tin Monaco", "country": "[Chưa có thông tin]"}
    monkeypatch.setattr(sub, "report_rows", lambda week: [dict(story)])
    messages = []

    def send(batch, owner, message):
        messages.append(message)
        return "sent" if len(messages) == 2 else "failed"

    assert sub.dispatch(DUE, send=send) == ["failed"]
    story["country"] = "Monaco"
    assert sub.dispatch(DUE, send=send) == ["sent"]
    assert "Quốc gia: Monaco" in plain(messages[-1])
    assert sub.history(STAFF, schedule["id"])[0]["items"][0]["country"] == "Monaco"
    assert sub.dispatch(DUE, send=send) == []


@pytest.mark.parametrize("replacement", [False, True])
def test_retry_refilters_countries_after_review(monkeypatch, replacement):
    schedule = create(filters={"countries": ["KR"]}, send_empty=False)
    stories = [{"id": "changed", "title": "Tin Monaco", "country": "Hàn Quốc", "country_code": "KR"}]
    monkeypatch.setattr(sub, "report_rows", lambda week: [dict(row) for row in stories])
    messages = []

    def send(batch, owner, message):
        messages.append(message)
        return "sent" if len(messages) == 2 else "failed"

    assert sub.dispatch(DUE, send=send) == ["failed"]
    stories[0].update(country="Monaco", country_code="MC")
    if replacement:
        stories.append({"id": "korea", "title": "Tin Hàn Quốc mới", "country": "Hàn Quốc", "country_code": "KR"})
    assert sub.dispatch(DUE, send=send) == (["sent"] if replacement else [])
    run = sub.history(STAFF, schedule["id"])[0]
    assert run["status"] == ("sent" if replacement else "empty")
    assert run["matched"] == int(replacement)
    assert [item["id"] for item in run["items"]] == (["korea"] if replacement else [])
    assert len(messages) == 1 + int(replacement)
    if replacement:
        assert "Tin Hàn Quốc mới" in plain(messages[-1])
        assert "Tin Monaco" not in plain(messages[-1])
    assert sub.dispatch(DUE, send=send) == []


def test_export_respects_owner_and_writes_title_as_text(monkeypatch):
    from io import BytesIO
    from openpyxl import load_workbook

    item = create()
    monkeypatch.setattr(sub, "report_rows", lambda _: [{"id": "sample", "title": "=1+1"}])
    sub.dispatch(DUE, send=lambda *args: "sent")
    with pytest.raises(PermissionError):
        sub.export_run(OTHER, item["id"], "2026-11-23")
    raw = sub.export_run(STAFF, item["id"], "2026-11-23")
    book = load_workbook(BytesIO(raw), read_only=True)
    try:
        cell = book.active["A2"]
        assert (cell.value, cell.data_type) == ("=1+1", "s")
    finally:
        book.close()


def test_email_links_use_public_dashboard_origin(monkeypatch):
    import dashboard_auth

    section = dict(id="abc", name="Lịch", filters={}, items=[], matched=0)
    monkeypatch.setattr(dashboard_auth, "_env", lambda: {
        "BC53_DASHBOARD_OAUTH_REDIRECT_URI": "https://report.example.com/auth/google/callback"})
    body = plain(sub.compose("2026-11-23", [section], stories=[]))
    assert "https://report.example.com/#/subscriptions?id=abc" in body
    assert "localhost" not in body
    monkeypatch.setattr(dashboard_auth, "_env", lambda: {})
    assert "http://localhost:8768/#/subscriptions?id=abc" in plain(sub.compose("2026-11-23", [section], stories=[]))


def test_email_matches_weekly_layout_top_five_and_excel(monkeypatch):
    from io import BytesIO

    from openpyxl import load_workbook

    import dashboard_auth

    monkeypatch.setattr(dashboard_auth, "_env", lambda: {})
    stories = [dict(id=f"s{i}", rank=10 - i, title=f"Tin {i}", summary=f"Tóm tắt {i}", scopes=["Ở cữ"],
                    dimension="Dịch vụ mới", country="Hàn Quốc", country_cell="Hàn Quốc", country_code="KR",
                    language="Tiếng Hàn", url=f"https://news.example/{i}", links=[], published="2026-11-25",
                    observed="2026-11-25", independent=1, score=2.0, check=[], groups=["Mạng xã hội"])
               for i in range(7)]
    items = [dict(id=s["id"], title=s["title"]) for s in stories]
    section = dict(id="abc", name="Lịch ở cữ MXH", filters={}, items=items, matched=9)
    message = sub.compose("2026-11-23", [section], stories=stories)
    assert message["Subject"] == "[MediReport] Lịch riêng: Lịch ở cữ MXH | Kỳ 23/11–29/11/2026"
    html = message.get_body(preferencelist=("html",)).get_content()
    assert "MEDIREPORT · LỊCH RIÊNG" in html and html.count('class="bc-num"') == 5
    assert html.index("Tin 6") < html.index("Tin 2")  # report order, not stored order
    assert "Tin 1" not in html and "gồm 7 tin điểm cao nhất" in html
    text = plain(message)
    assert "5 tin nổi bật" in text and "Quốc gia: Hàn Quốc" in text
    files = [part for part in message.iter_attachments()]
    assert [part.get_filename() for part in files] == ["MediReport-lich-o-cu-mxh-2026-11-23.xlsx"]
    book = load_workbook(BytesIO(files[0].get_content()))
    assert book.sheetnames == ["Danh sách tin", "Thông tin lịch"]
    sheet = book["Danh sách tin"]
    assert [sheet.cell(r, 2).value for r in range(2, 9)] == [f"Tin {i}" for i in range(6, -1, -1)]
    assert sheet.cell(1, 2).value == "Tiêu đề" and sheet.cell(2, 9).hyperlink.target == "https://news.example/6"


@pytest.mark.parametrize("test, prefix", [(False, "Lịch riêng"), (True, "Thử lịch")])
def test_digest_subject_preserves_vietnamese_spaces_after_serializing(test, prefix):
    from email import policy
    from email.parser import BytesParser

    section = dict(id="sample", name="Dịch vụ ở cữ MXH", filters={}, items=[], matched=0)
    digest = sub.compose("2026-11-23", [section], base_url="https://example.invalid", test=test, stories=[])
    expected = f"[MediReport] {prefix}: Dịch vụ ở cữ MXH | Kỳ 23/11–29/11/2026"
    message = BytesParser(policy=policy.default).parsebytes(digest.as_bytes())
    assert str(message["Subject"]) == expected
