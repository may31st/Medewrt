import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
from email import policy
from email.parser import BytesParser
from functools import partial
from threading import Event

import pytest
from openpyxl import load_workbook

import delivery
import report_operations
import screen
import watchlist
from test_report_phase import FakeJev, FakeLuna


EXCEL_NAME = "Lịch theo dõi_Kỳ 30.11–06.12.2026.xlsx"


@pytest.mark.parametrize(("stamp", "name"), [
    ("2026-12-03T06:30:00+07:00", EXCEL_NAME),
    ("2026-12-07T06:30:00+07:00", EXCEL_NAME),
    ("2027-01-04T06:30:00+07:00", "Lịch theo dõi_Kỳ 28.12.2026–03.01.2027.xlsx"),
])
def test_excel_filename_uses_the_collection_week(stamp, name):
    import watch_report

    assert watch_report.excel_filename(stamp) == name


def test_watch_uses_official_ranking_and_weekly_excel_columns(report_run, tmp_path, monkeypatch):
    import watch_report
    from weekly_report import COLUMNS

    monkeypatch.setattr(watch_report, "REPORTS", tmp_path / "reports")
    class LowUsefulness(FakeJev):
        def call(self, stage, state, questions):
            result = super().call(stage, state, questions)
            if "bãi xe" in state.get("content", ""):
                for name in ("scope_confinement", "scope_postpartum"):
                    if name in result:
                        result[name] = {"type": "noul", "noul": 0.0}
            for name in ("usefulness", "usefulness_v3b"):
                if name in result:
                    result[name] = {"type": "score", "score": 1, "confidence": 1, "probabilities": {"1": 1.0}}
            return result

    options = {"jev": LowUsefulness(), "luna": FakeLuna(), "cache": screen.Cache(None)}
    folder = watch_report.build(report_run, model_options=lambda _: options)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["official_ranking"] == "SJF"
    assert manifest["thresholds"]["floor_usefulness"] is None
    assert manifest["top"] == manifest["rankings"]["SJF"][:5]
    assert manifest["stage_model_costs"].keys() >= {"screen", "write", "rank"}
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    assert next(d for d in decisions if d["url"].endswith("/parking"))["route"] == "drop"
    book = load_workbook(folder / EXCEL_NAME)
    assert book.sheetnames == ["Danh sách tin", "Tổng hợp kỳ"]
    sheet = book["Danh sách tin"]
    assert [cell.value for cell in sheet[1]] == [name for name, *rest in COLUMNS]
    points = [row[12] for row in sheet.iter_rows(min_row=2, values_only=True)]
    assert points and all(isinstance(p, (int, float)) and p < 1.7 for p in points)


@pytest.fixture
def report_run(tmp_path, monkeypatch):
    import watch_report

    monkeypatch.setattr(watch_report, "official_models",
                        lambda _: {"jev": FakeJev(), "luna": FakeLuna(), "cache": screen.Cache(None)})
    monkeypatch.setattr(watch_report.telemetry, "configure", lambda: None)
    monkeypatch.setattr(watchlist, "DATABASE", tmp_path / "watch.sqlite3")
    target = watchlist.save_target({"name": "Bệnh viện thử", "links": ["https://example.com/"]})
    with closing(watchlist.connect()) as db, db:
        db.execute("INSERT INTO watch_runs VALUES (?, ?, ?, 'partial', ?)",
                   ("a" * 32, "2026-12-07T07:00:00+07:00", "2026-12-07T07:03:00+07:00",
                    '{"websites":1,"social":1,"errors":1,"notes":[]}'))
        events = [
            ("price_changed", "Gói sinh", "20.000.000", "21.000.000", "https://example.com/price"),
            ("offer_new", "🌈 Ưu đãi gói sinh", "", "", "https://example.com/offer"),
            ("post_new", '=HYPERLINK("x")', "", "", "https://example.com/post/1"),
            ("post_new", "Bài về chăm sóc sau sinh 2", "", "", "https://example.com/post/2"),
            ("post_new", "Bài về chăm sóc sau sinh 3", "", "", "https://example.com/post/3"),
            ("post_new", "Bài về chăm sóc sau sinh 4", "", "", "https://example.com/post/4"),
            ("post_new", "Bài trùng", "", "", "https://example.com/post/4"),
            ("content_new", "Giờ mở cửa bãi xe", "", "", "https://example.com/parking"),
            ("link_error", "Lỗi thử", "", "", "https://example.com/error"),
        ]
        for i, event in enumerate(events):
            db.execute(f"INSERT INTO watch_events ({watchlist.EVENT_COLUMNS}) "
                       f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {watchlist.NEXT_SEQ})",
                       (str(i), target["id"], target["links"][0]["id"], *event,
                        "2026-12-07T07:00:00+07:00", "a" * 32))
        snapshot = {"posts": [{"url": "https://example.com/offer", "text": "⭐ Ưu đãi gói sinh 10%."}]}
        db.execute("INSERT INTO watch_snapshots VALUES (?, ?, 'fixture', ?)",
                   (target["links"][0]["id"], "2026-12-07T07:00:00+07:00", json.dumps(snapshot)))
    return "a" * 32


def test_build_watch_report_selects_top_five_with_complete_safe_excel(report_run, tmp_path, monkeypatch):
    import watch_report

    monkeypatch.setattr(watch_report, "REPORTS", tmp_path / "reports")
    folder = watch_report.build(report_run)
    assert watch_report.build(report_run) == folder
    msg = BytesParser(policy=policy.default).parsebytes((folder / "QuanTam.eml").read_bytes())
    assert str(msg["Subject"]).startswith("[MediReport] Lịch theo dõi")
    plain = msg.get_body(preferencelist=("plain",)).get_content()
    html = msg.get_body(preferencelist=("html",)).get_content()
    assert ">Tin nổi bật</h2>" in html and "\nTin nổi bật\n" in plain
    assert all(icon not in html and icon not in plain for icon in ("🌈", "⭐"))
    assert html.count('<td class="bc-num"') == 5
    assert "Lỗi thử" not in html
    book = load_workbook(folder / EXCEL_NAME)
    assert book.sheetnames == ["Danh sách tin", "Tổng hợp kỳ"]
    sheet = book["Danh sách tin"]
    assert sheet["M1"].value == "Điểm xếp hạng"
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert sheet.max_row == 1 + manifest["in_file"]
    records = watch_report.weekly.read_jsonl(folder / manifest["snapshot"])
    assert all("🌈" not in r["title"] and "⭐" not in r["evidence_excerpt"] for r in records)
    assert all(c.data_type != "f" for row in sheet for c in row)
    attachment, = msg.iter_attachments()
    assert attachment.get_filename() == EXCEL_NAME
    assert attachment.get_payload(decode=True) == (folder / EXCEL_NAME).read_bytes()


def test_watch_delivery_sends_once_only_to_enabled_accounts(report_run, tmp_path, monkeypatch):
    import watch_report

    monkeypatch.setattr(watch_report, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(delivery, "DATABASE", tmp_path / "delivery.sqlite3")
    monkeypatch.setattr(report_operations, "mail_ready", lambda: True)
    monkeypatch.setattr(report_operations, "sender_address", lambda: "sender@example.com")
    sent = []

    class Mail:
        def send_message(self, msg):
            sent.append(str(msg["To"]))

    @contextmanager
    def connection():
        yield Mail()

    monkeypatch.setattr(report_operations, "mail_connection", connection)
    delivery.recipient_settings(email="on@gmail.com", add=True)
    delivery.recipient_settings(email="off@gmail.com", add=True)
    delivery.recipient_settings(email="off@gmail.com", enabled=False)
    with pytest.raises(FileNotFoundError):
        watch_report.send(report_run)
    watch_report.build(report_run)
    assert watch_report.send(report_run) == {"sent": 1}
    assert watch_report.send(report_run) == {"sent": 1}
    assert sent == ["on@gmail.com"]
    with closing(delivery.connect(delivery.DATABASE)) as db:
        assert not db.execute("SELECT 1 FROM published_items").fetchone()


def test_scheduled_watch_builds_before_sending_and_skips_empty(report_run, tmp_path, monkeypatch):
    import watch_report

    monkeypatch.setattr(watch_report, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(watchlist, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(watchlist, "run", lambda *args, **kw: {"run_id": report_run, "status": "ok"})
    with closing(watchlist.connect()) as db, db:
        db.execute("DELETE FROM watch_events WHERE run_id=?", (report_run,))

    def unexpected_delivery(*args, **kwargs):
        pytest.fail("A report without changes should not be mailed.")

    monkeypatch.setattr(report_operations, "deliver", unexpected_delivery)
    assert watchlist.main(["run"]) == 0
    assert not watch_report.report_path(report_run).exists()
    assert watchlist.main(["run", "--send-report"]) == 0
    folder = watch_report.report_path(report_run)
    assert (folder / EXCEL_NAME).is_file() and (folder / "QuanTam.eml").is_file()
    assert watch_report.send(report_run) == {"skipped_empty": 1}


def test_report_survives_a_malformed_cached_source_link(report_run, tmp_path, monkeypatch):
    import watch_report

    monkeypatch.setattr(watch_report, "REPORTS", tmp_path / "reports")
    with closing(watchlist.connect()) as db, db:
        db.execute("UPDATE watch_events SET url=? WHERE id='0'", ("https://example.com/p\x00rice",))
    folder = watch_report.build(report_run)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    records = watch_report.weekly.read_jsonl(folder / manifest["snapshot"])
    assert any(r["url"] == "https://example.com/" and "21.000.000" in r["evidence_excerpt"] for r in records)
    msg = BytesParser(policy=policy.default).parsebytes((folder / "QuanTam.eml").read_bytes())
    assert "\x00" not in msg.get_body(preferencelist=("html",)).get_content()


def test_interrupted_build_can_be_retried_without_partial_report(report_run, tmp_path, monkeypatch):
    import watch_report

    monkeypatch.setattr(watch_report, "REPORTS", tmp_path / "reports")

    def interrupted(*args, **kwargs):
        raise OSError("interrupted build")

    with monkeypatch.context() as m:
        m.setattr(watch_report, "compose", interrupted)
        with pytest.raises(OSError, match="interrupted build"):
            watch_report.build(report_run)
    assert list(watch_report.REPORTS.iterdir()) == []
    assert (watch_report.build(report_run) / "manifest.json").is_file()


@pytest.fixture
def ready_delivery(report_run, tmp_path, monkeypatch):
    import watch_report

    monkeypatch.setattr(watch_report, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(delivery, "DATABASE", tmp_path / "delivery.sqlite3")
    monkeypatch.setattr(report_operations, "mail_ready", lambda: True)
    monkeypatch.setattr(report_operations, "sender_address", lambda: "sender@example.com")
    watch_report.build(report_run)
    return watch_report


def test_watch_delivery_retries_only_confirmed_failure(ready_delivery, report_run, monkeypatch):
    addresses = ("first@gmail.com", "second@gmail.com", "third@gmail.com")
    for address in addresses:
        delivery.recipient_settings(email=address, add=True)
    seen = []

    class Mail:
        def send_message(self, msg):
            address = str(msg["To"])
            seen.append(address)
            if address == addresses[1] and seen.count(address) == 1:
                raise report_operations.MailRefused()
            if address == addresses[2]:
                raise OSError("connection lost after acceptance")

    @contextmanager
    def connection():
        yield Mail()

    monkeypatch.setattr(report_operations, "mail_connection", connection)
    with pytest.raises(ValueError, match="gián đoạn"):
        ready_delivery.send(report_run)
    assert ready_delivery.send(report_run) == {"sent": 2, "unknown": 1}
    assert seen == [*addresses, addresses[1]]


def test_watch_delivery_claim_blocks_overlapping_send(ready_delivery, report_run, monkeypatch):
    delivery.recipient_settings(email="on@gmail.com", add=True)
    entered, release = Event(), Event()
    seen = []

    class Mail:
        def send_message(self, msg):
            seen.append(str(msg["To"]))
            entered.set()
            assert release.wait(10)

    @contextmanager
    def connection():
        yield Mail()

    monkeypatch.setattr(report_operations, "mail_connection", connection)
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(ready_delivery.send, report_run)
        try:
            assert entered.wait(10)
            second = workers.submit(ready_delivery.send, report_run)
            assert second.result(timeout=10) == {"unknown": 1}
        finally:
            release.set()
        assert first.result(timeout=10) == {"sent": 1}
    assert seen == ["on@gmail.com"]


def test_scheduled_watch_runs_from_provider_data_to_email(ready_delivery, monkeypatch, tmp_path):
    import apify_sources

    now = datetime.fromisoformat("2026-12-10T06:00:00+07:00")
    page = "https://facebook.com/provider-fixture"
    watchlist.save_target({"name": "Bệnh viện nguồn thử", "links": [page]}, now=now)
    posts = [
        {"facebookUrl": page, "url": f"{page}/posts/{i}", "time": "2026-12-09T12:00:00Z",
         "text": f"Gói sinh số {i}" if i else "Ưu đãi gói sinh"}
        for i in range(7)
    ]
    posts.append(dict(posts[0], url=f"{page}/posts/invalid", time="2026-12-09T12:00:00"))
    monkeypatch.setattr(watchlist, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(watchlist, "run", partial(watchlist.run, now=now, robots=lambda _: False))
    monkeypatch.setattr(watchlist, "_env", lambda: {watchlist.WATCH_TOKEN_ENV: "fixture"})
    monkeypatch.setattr(apify_sources, "check_budget", lambda *args: None)
    monkeypatch.setattr(apify_sources, "run_actor", lambda *args, **kwargs: posts)
    monkeypatch.setattr(apify_sources, "ACCOUNT_LOCKS", tmp_path / "apify-locks")
    delivery.recipient_settings(email="on@gmail.com", add=True)
    messages = []

    class Mail:
        def send_message(self, message):
            messages.append(message)

    @contextmanager
    def connection():
        yield Mail()

    monkeypatch.setattr(report_operations, "mail_connection", connection)
    assert watchlist.main(["run", "--send-report"]) == 0
    message, = messages
    html = message.get_body(preferencelist=("html",)).get_content()
    assert ">Tin nổi bật</h2>" in html and "7 tin qua sàng lọc" in html and "có lỗi hoặc thiếu dữ liệu" in html
    assert html.count('<td class="bc-num"') == 5
    attachment, = message.iter_attachments()
    assert attachment.get_filename() == "Lịch theo dõi_Kỳ 07.12–13.12.2026.xlsx"
    assert watchlist.overview()["last_run"]["status"] == "partial"


def test_apify_collect_and_watch_share_only_the_watch_account_lock(tmp_path, monkeypatch):
    import apify_sources as apify

    monkeypatch.setattr(apify, "ACCOUNT_LOCKS", tmp_path)
    seen = Event()
    attempted = Event()
    env = {apify.WATCH_TOKEN_ENV: "shared-fixture"}

    def collect():
        attempted.set()
        with apify.route_slot("shared-fixture", env):
            seen.set()

    with ThreadPoolExecutor(max_workers=1) as workers:
        with apify.account_slot("shared-fixture"):
            future = workers.submit(collect)
            assert attempted.wait(5)
            assert not seen.wait(0.15)
            with apify.route_slot("private-fixture", env):
                assert not seen.is_set()
        future.result(timeout=5)
    assert seen.is_set()
