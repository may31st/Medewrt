from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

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
        200, {"week": "2026-11-23", "available": True, "matched": 0, "stories": []})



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
    message["Subject"] = "Lịch theo dõi"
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
    assert message["Subject"] == "[MediReport] Lịch theo dõi: Lịch ở cữ MXH | Kỳ 23/11–29/11/2026"
    html = message.get_body(preferencelist=("html",)).get_content()
    assert "MEDIREPORT · LỊCH THEO DÕI" in html and html.count('class="bc-num"') == 5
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
    assert sheet.cell(1, 2).value == "Tiêu đề" and sheet.cell(2, 8).hyperlink.target == "https://news.example/6"


@pytest.mark.parametrize("test, prefix", [(False, "Lịch theo dõi"), (True, "Thử lịch")])
def test_digest_subject_preserves_vietnamese_spaces_after_serializing(test, prefix):
    from email import policy
    from email.parser import BytesParser

    section = dict(id="sample", name="Dịch vụ ở cữ MXH", filters={}, items=[], matched=0)
    digest = sub.compose("2026-11-23", [section], base_url="https://example.invalid", test=test, stories=[])
    expected = f"[MediReport] {prefix}: Dịch vụ ở cữ MXH | Kỳ 23/11–29/11/2026"
    message = BytesParser(policy=policy.default).parsebytes(digest.as_bytes())
    assert str(message["Subject"]) == expected
