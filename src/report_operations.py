"""On-demand report generation and Gmail delivery for the local dashboard."""
import base64
import json
import os
import re
import smtplib
import ssl
import subprocess
import sys
import logging
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from email.parser import BytesParser
from email.utils import format_datetime
from pathlib import Path
from threading import Lock, Thread
from uuid import uuid4

import delivery
from baseline import VN, eligible, run
from baseline_report import save_atomic
from jev import Jev, RoutedProvider
from luna import Luna
from report_email import REPORT_EMAIL_POLICY, subject_text

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines() if (ROOT / ".env").exists() else ():
    name, separator, value = line.partition("=")
    if separator and name.strip() in {"OPENAI_API_KEY", "TYPESAFE_API_KEY", "BC53_GMAIL_APP_PASSWORD", "BC53_GMAIL_ADDRESS",
                                      "BC53_GMAIL_OAUTH_CLIENT_ID", "BC53_GMAIL_OAUTH_CLIENT_SECRET",
                                      "BC53_GMAIL_OAUTH_REFRESH_TOKEN"}:
        os.environ.setdefault(name.strip(), value.strip())
RUNS = ROOT / "reports" / "dashboard-runs"
# 19/11/2026: the owner's account sends through the Gmail API with OAuth (scope gmail.send only, so no SMTP/IMAP).
OAUTH_KEYS = ("BC53_GMAIL_OAUTH_CLIENT_ID", "BC53_GMAIL_OAUTH_CLIENT_SECRET", "BC53_GMAIL_OAUTH_REFRESH_TOKEN",
              "BC53_GMAIL_ADDRESS")
GMAIL_SEND = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
TOKEN_URL = "https://oauth2.googleapis.com/token"
LOCK = Lock()
STATUS_LOCK = Lock()
ACTIVE = None


def smtp_password():
    return "".join(os.environ.get("BC53_GMAIL_APP_PASSWORD", "").split())


def oauth_ready():
    return all(os.environ.get(name, "").strip() for name in OAUTH_KEYS)


def sender_address():
    return os.environ.get("BC53_GMAIL_ADDRESS", "").strip()


def mail_ready():
    return oauth_ready() or bool(sender_address() and smtp_password())


class MailRefused(Exception):
    """One message was refused (bad recipient, rejected content); the other recipients still get theirs."""


class MailAuthError(Exception):
    pass


class GmailApi:
    """Same send_message() as smtplib.SMTP, through the Gmail API; the access token comes from the refresh token."""

    def __init__(self, opener=None):
        from urllib.request import urlopen
        self.open = opener or urlopen
        self.token = None

    def __enter__(self):
        from urllib.error import HTTPError
        from urllib.parse import urlencode
        from urllib.request import Request
        body = urlencode(dict(client_id=os.environ["BC53_GMAIL_OAUTH_CLIENT_ID"].strip(),
                              client_secret=os.environ["BC53_GMAIL_OAUTH_CLIENT_SECRET"].strip(),
                              refresh_token=os.environ["BC53_GMAIL_OAUTH_REFRESH_TOKEN"].strip(),
                              grant_type="refresh_token")).encode()
        try:
            with self.open(Request(TOKEN_URL, data=body), timeout=30) as response:
                self.token = json.load(response)["access_token"]
        except HTTPError:
            raise MailAuthError() from None
        return self

    def __exit__(self, *exc):
        self.token = None
        return False

    def send_message(self, message):
        from urllib.error import HTTPError
        from urllib.request import Request
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        request = Request(GMAIL_SEND, data=json.dumps({"raw": raw}).encode(),
                          headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with self.open(request, timeout=60) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise MailAuthError() from None
            if exc.code == 400:
                raise MailRefused() from None
            raise OSError(f"Gmail API HTTP {exc.code}") from None


def mail_connection():
    if oauth_ready():
        return GmailApi()
    return _Smtp()


class _Smtp:
    def __enter__(self):
        self.smtp = smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=25, context=ssl.create_default_context())
        try:
            self.smtp.login(sender_address(), smtp_password())
        except smtplib.SMTPAuthenticationError:
            self.smtp.close()
            raise MailAuthError() from None
        return self.smtp

    def __exit__(self, *exc):
        try:
            self.smtp.quit()
        except Exception:  # the connection may already be gone; delivery state is in the database
            pass
        return False


def run_path(run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("Mã lượt chạy không hợp lệ.")
    return RUNS / run_id


def write_state(folder, state):
    with STATUS_LOCK:
        save_atomic(folder / "status.json", json.dumps(state, ensure_ascii=False).encode("utf-8"))


def read_state(folder):
    with STATUS_LOCK:
        return json.loads((folder / "status.json").read_text(encoding="utf-8"))


def latest():
    with STATUS_LOCK:
        states = sorted(RUNS.glob("*/status.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return states[0].parent.name if states else None


def status(run_id=None):
    run_id = run_id or ACTIVE or latest()
    addresses = [row["email"] for row in delivery.recipient_settings() if row["enabled"]]
    config = dict(recipients=addresses, sender=sender_address(), gmail_ready=mail_ready(),
                  luna_ready=bool(os.environ.get("OPENAI_API_KEY")),
                  jev_ready=bool(os.environ.get("TYPESAFE_API_KEY")))
    if not run_id:
        return dict(config=config, run=None)
    folder = run_path(run_id)
    state = read_state(folder)
    if state["phase"] in {"queued", "collecting", "processing"} and ACTIVE != run_id:
        state.update(phase="failed", message="Máy chủ đã dừng giữa lượt chạy. Hãy tạo lượt mới.")
    return dict(config=config, run=dict(state, id=run_id, delivery=delivery_states(run_id)))


def launch(data):
    global ACTIVE
    start, through = (date.fromisoformat(data[field]) for field in ("start", "through"))
    today = datetime.now(VN).date()
    profile = data.get("profile")
    collect = data.get("collect")
    if not start <= through < today:
        raise ValueError("Chọn khoảng ngày hợp lệ đã kết thúc, theo giờ Việt Nam.")
    if profile not in ("baseline", "jev") or type(collect) is not bool:
        raise ValueError("Chọn chế độ chạy hợp lệ.")
    days = max(14, (today-start).days+1)
    if not os.environ.get("OPENAI_API_KEY"):
        raise ValueError("Máy chủ chưa có OPENAI_API_KEY.")
    if profile == "jev" and not os.environ.get("TYPESAFE_API_KEY"):
        raise ValueError("Máy chủ chưa có TYPESAFE_API_KEY.")
    with LOCK:
        if ACTIVE:
            raise ValueError("Một kỳ đang chạy. Hãy đợi lượt đó hoàn tất.")
        run_id = uuid4().hex
        folder = run_path(run_id)
        folder.mkdir(parents=True)
        state = dict(phase="queued", start=start.isoformat(), through=through.isoformat(),
                     profile=profile, collect=collect, message="Đang chuẩn bị.")
        write_state(folder, state)
        ACTIVE = run_id
        Thread(target=worker, args=(run_id, state, start, through, days), daemon=True).start()
    return run_id


def worker(run_id, state, start, through, days):
    global ACTIVE
    folder = run_path(run_id)
    command = [sys.executable, "-X", "utf8", "-B", str(ROOT / "src/collect.py")]
    coverage = "unknown"
    try:
        if state["collect"]:
            state.update(phase="collecting", message="Đang quét các tuyến tự động. Newsletter dùng dữ liệu đã nhập.")
            write_state(folder, state)
            arguments = ["run", "--days", str(min(days, 90))]
            if days > 90:
                arguments += ["--historical-from", str(start), "--historical-through", str(through)]
                coverage = "partial"
            result = subprocess.run(command+arguments, cwd=ROOT,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    timeout=1800, check=False)
            if result.returncode not in (0, 1):
                raise ValueError("Bộ thu thập dừng trước khi hoàn tất.")
            if result.returncode == 1:
                coverage = "partial"
        state.update(phase="processing", message="Đang lọc kỳ, xử lý AI và tạo Excel.")
        write_state(folder, state)
        subprocess.run(command+["export","--output",str(folder / "items.jsonl")], cwd=ROOT,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=True)
        end = through + timedelta(days=1)
        with (folder / "items.jsonl").open(encoding="utf-8") as snapshot:
            rows = [json.loads(line) for line in snapshot]
        rows = [row for row in rows if eligible(row.get("published_at"), start, end)
                or (not row.get("published_at") and eligible(row.get("observed_at"), start, end))]
        profile = state["profile"]
        luna = Luna(os.environ["OPENAI_API_KEY"], 300)
        jev = Jev(os.environ["TYPESAFE_API_KEY"]) if profile=="jev" else None
        with closing(delivery.connect(delivery.DATABASE)) as db:
            published = [item_id for (item_id,) in db.execute("SELECT item_id FROM published_items")]
        manifest = run(rows, end, folder / profile, RoutedProvider(luna, jev, profile, 300),
                       coverage=coverage, start=start, history=published)
        state.update(phase="ready", stats=manifest["stats"], coverage=manifest["coverage"],
                     message="Đã tạo báo cáo.")
    except subprocess.TimeoutExpired:
        state.update(phase="failed", message="Tác vụ vượt thời gian chờ. Kiểm tra nguồn trước khi chạy lại.")
    except Exception as exc:
        logging.error("BC53 run %s failed: %s", run_id, type(exc).__name__)
        state.update(phase="failed", message="Không tạo được báo cáo. Kiểm tra kho dữ liệu và cấu hình model.")
    finally:
        try:
            write_state(folder, state)
        finally:
            with LOCK:
                ACTIVE = None


def delivery_states(run_id):
    with closing(delivery.connect(delivery.DATABASE)) as db:
        return dict(db.execute("SELECT email, state FROM send_attempts WHERE run_id=?", (run_id,)))


def send(run_id):
    folder = run_path(run_id)
    state = read_state(folder)
    if state["phase"] != "ready":
        raise ValueError("Báo cáo chưa sẵn sàng.")
    if not mail_ready():
        raise ValueError("Chưa cấu hình Gmail (OAuth hoặc mật khẩu ứng dụng) trên máy chủ.")
    if not state["stats"]["approved"]:
        raise ValueError("Kỳ này chưa có tin qua kiểm tra để gửi.")
    addresses = [row["email"] for row in delivery.recipient_settings() if row["enabled"]]
    if not addresses:
        raise ValueError("Danh sách người nhận đang bật trống.")
    report = folder / state["profile"]
    original = (report / "BC53.eml").read_bytes()
    decisions = json.loads((report / "decisions.json").read_text(encoding="utf-8"))
    return deliver(run_id, original, [row["item_id"] for row in decisions if row["status"] == "approved"])


def deliver(run_id, original, item_ids, *, resend=False, record_published=True, sent_now=None, only=None, sender_test=False):
    """Send one prepared e-mail to every enabled recipient once per run_id; used by the dashboard and by the
    scheduled weekly report (weekly_report.py send), which also sends weeks with no news (BRD FR-07).
    resend: also send to addresses already marked sent (the admin confirmed a second copy).
    record_published: off for custom periods, so their items stay available to the weekly report.
    sent_now: list that receives the addresses actually sent in this call (the rest were skipped)."""
    if not mail_ready():
        raise ValueError("Chưa cấu hình Gmail (OAuth hoặc mật khẩu ứng dụng) trên máy chủ.")
    addresses = [row["email"] for row in delivery.recipient_settings() if row["enabled"]]
    if only is not None:
        addresses = [only] if (only in {email.casefold() for email in addresses}
                               or (sender_test and only == sender_address().casefold())) else []
    if not addresses:
        raise ValueError("Danh sách người nhận đang bật trống.")
    approved_ids = [(item,) for item in item_ids]
    existing = delivery_states(run_id)
    with closing(delivery.connect(delivery.DATABASE)) as db:
        pending = [email for email in addresses if existing.get(email) not in ({"unknown"} if resend else {"sent", "unknown"})]
        if pending:
            try:
                with mail_connection() as smtp:
                    for email in pending:
                        if send_one(db, smtp, run_id, email, original, approved_ids, resend=resend,
                                    record_published=record_published) and sent_now is not None:
                            sent_now.append(email)
            except MailAuthError:
                raise ValueError("Gmail từ chối đăng nhập. Kiểm tra OAuth (refresh token) hoặc mật khẩu ứng dụng.") from None
            except (OSError, smtplib.SMTPException):
                raise ValueError("Kết nối Gmail bị gián đoạn. Kiểm tra trạng thái từng địa chỉ trước khi thử lại.") from None
    return delivery_states(run_id)


def send_one(db, smtp, run_id, email, original, approved_ids, *, resend=False, record_published=True):
    """True when this call sent the message."""
    with db:
        claimed = db.execute(f"""
            INSERT INTO send_attempts VALUES (?, ?, 'unknown')
            ON CONFLICT(run_id, email) DO UPDATE SET state='unknown'
            WHERE send_attempts.state IN ({"'failed', 'sent'" if resend else "'failed'"})
        """, (run_id, email))
    if not claimed.rowcount:
        return False
    message = BytesParser(policy=REPORT_EMAIL_POLICY).parsebytes(original)
    for header in ("Bcc","To","From","Date","Message-ID"):
        del message[header]
    message.replace_header("Subject", subject_text(message).removeprefix("[XEM TRƯỚC] "))
    message["From"] = sender_address()
    message["To"] = email
    message["Date"] = format_datetime(datetime.now(timezone.utc))
    message["Message-ID"] = f"<{run_id}.{uuid4().hex}@gmail.com>"
    try:
        smtp.send_message(message)
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError, MailRefused):
        with db:
            db.execute("UPDATE send_attempts SET state='failed' WHERE run_id=? AND email=?", (run_id,email))
        return False
    with db:
        db.execute("UPDATE send_attempts SET state='sent' WHERE run_id=? AND email=?", (run_id,email))
        db.execute("INSERT INTO deliveries VALUES (?, ?)", (str(message["Message-ID"]), datetime.now(timezone.utc).isoformat()))
        if not record_published:
            return True
        db.executemany("INSERT INTO published_items VALUES (?) ON CONFLICT DO NOTHING", approved_ids)
        week = re.fullmatch(r"weekly-(\d{4}-\d{2}-\d{2})", run_id)
        if week:  # ghi tin thuộc tuần nào, để dựng lại chính tuần đó không loại tin của nó (delivery.published_weeks)
            db.executemany("INSERT INTO published_weeks VALUES (?, ?) ON CONFLICT DO NOTHING",
                           [(i, week.group(1)) for (i,) in approved_ids])
    return True
