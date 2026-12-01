"""Weekly personal digests over completed official reports."""
import argparse
import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import dashboard_data as data
import delivery
from filters import fold, matches

DATABASE = Path(__file__).resolve().parents[1] / "data" / "subscriptions.sqlite3"
VN = timezone(timedelta(hours=7))
LIMIT = 3
WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ nhật")
FILTER_LABELS = dict(scopes="Phạm vi", dimensions="Chiều thông tin", source_groups="Nhóm nguồn",
                     platforms="Nền tảng", countries="Quốc gia", themes="Chủ đề", languages="Ngôn ngữ",
                     keywords="Từ khóa", min_level="Mức hữu ích tối thiểu", exclude_flagged="Bỏ tin bị cờ")
SCHEMA = """
CREATE TABLE IF NOT EXISTS subscriptions (
    id TEXT PRIMARY KEY, owner_email TEXT NOT NULL, name TEXT NOT NULL, filters TEXT NOT NULL,
    weekday INTEGER NOT NULL, time TEXT NOT NULL, max_items INTEGER NOT NULL, send_empty INTEGER NOT NULL,
    active INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS subscriptions_owner ON subscriptions(owner_email);
CREATE TABLE IF NOT EXISTS subscription_runs (
    sub_id TEXT NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
    period_key TEXT NOT NULL, matched INTEGER NOT NULL, items TEXT NOT NULL, status TEXT NOT NULL,
    batch_id TEXT, finished_at TEXT, PRIMARY KEY(sub_id, period_key)
);
CREATE TABLE IF NOT EXISTS subscription_items (
    sub_id TEXT NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL, PRIMARY KEY(sub_id, item_id)
);
CREATE TABLE IF NOT EXISTS digest_batches (
    id TEXT PRIMARY KEY, owner_email TEXT NOT NULL, status TEXT NOT NULL, attempt_day TEXT
);
"""


def connect():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


def enabled_recipients():
    return {row["email"].casefold() for row in delivery.recipient_settings() if row["enabled"]}


def filter_options():
    from weekly_report import LANGUAGES_VI

    registry = data.read_json(data.ROOT / "sources.json")
    codes = data.countries.COUNTRIES.keys() | data.countries.ISO_NAMES_VI.keys()
    return {
        "scopes": {v: v for v in (*data.ARTICLE_SCOPES.values(), *data.SCOPE_KINDS)},
        "dimensions": {v: v for v in data.DIMENSIONS},
        "source_groups": {v: v for v in data.GROUP_ORDER},
        "platforms": {v: v for v in sorted({data.report_platform(k, registry) for k in registry})},
        "countries": {k: data.country_name(k) for k in sorted(codes, key=data.country_name)},
        "themes": data.THEME_NAME,
        "languages": {data.report_language(k): name for k, name in sorted(LANGUAGES_VI.items(), key=lambda pair: pair[1])},
    }


def clean_text(value, length):
    if not isinstance(value, str) or not value.strip() or len(value) > length or any(
            unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("Văn bản trống, quá dài hoặc có ký tự không hợp lệ.")
    return value.strip()


def clean_filters(filters):
    if not isinstance(filters, dict) or filters.keys() - FILTER_LABELS.keys():
        raise ValueError("Bộ lọc không hợp lệ.")
    out = {}
    options = filter_options()
    for key, allowed in options.items():
        values = filters.get(key, [])
        if not isinstance(values, list) or any(not isinstance(v, str) or v not in allowed for v in values):
            raise ValueError(f"{FILTER_LABELS[key]} không hợp lệ.")
        if values:
            out[key] = list(dict.fromkeys(values))
    words = filters.get("keywords", [])
    if not isinstance(words, list) or len(words) > 10:
        raise ValueError("Chỉ nhập tối đa 10 cụm từ khóa.")
    if words:
        words = [clean_text(word, 80) for word in words]
        if not all(fold(word) for word in words):
            raise ValueError("Có từ khóa không hợp lệ.")
        out["keywords"] = list(dict.fromkeys(words))
    level, flagged = filters.get("min_level", 0), filters.get("exclude_flagged", False)
    if type(level) is not int or not 0 <= level <= 3 or type(flagged) is not bool:
        raise ValueError("Mức hữu ích hoặc cờ không hợp lệ.")
    if level:
        out["min_level"] = level
    if flagged:
        out["exclude_flagged"] = flagged
    return out


def read_subscription(row):
    return dict(row, filters=json.loads(row["filters"]), send_empty=bool(row["send_empty"]),
                active=bool(row["active"]))


def own(db, user, schedule_id):
    if not isinstance(schedule_id, str) or not re.fullmatch(r"[a-f0-9]{32}", schedule_id):
        raise ValueError("Mã lịch không hợp lệ.")
    row = db.execute("SELECT * FROM subscriptions WHERE id=?", (schedule_id,)).fetchone()
    if row is None:
        raise FileNotFoundError(schedule_id)
    if user["role"] != "admin" and user["email"].casefold() != row["owner_email"]:
        raise PermissionError("Bạn chỉ có quyền dùng lịch của mình.")
    return read_subscription(row)


def list_view(user, owner=None):
    enabled = enabled_recipients()
    with closing(connect()) as db:
        query = "SELECT * FROM subscriptions"
        args = ()
        if user["role"] != "admin":
            if owner and owner.casefold() != user["email"].casefold():
                raise PermissionError("Bạn chỉ có quyền dùng lịch của mình.")
            owner = user["email"]
        if owner:
            query += " WHERE owner_email=?"
            args = (owner.casefold(),)
        schedules = []
        for row in db.execute(query + " ORDER BY owner_email, name", args):
            item = read_subscription(row)
            last = db.execute(
                "SELECT period_key, matched, status, finished_at FROM subscription_runs WHERE sub_id=? "
                "ORDER BY period_key DESC LIMIT 1", (item["id"],)).fetchone()
            schedules.append(dict(item, eligible=item["owner_email"] in enabled, last=dict(last) if last else None))
    weeks = [w["monday"] for w in data.weeks() if w["kind"] == "official"]
    return dict(subscriptions=schedules, recipients=sorted(enabled) if user["role"] == "admin" else [],
                weeks=weeks, options=filter_options(), limit=LIMIT)


def change(user, body, now=None):
    action = body.get("action")
    if action not in ("create", "update", "delete", "toggle"):
        raise ValueError("Thao tác lịch không hợp lệ.")
    enabled = enabled_recipients()
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        previous = own(db, user, body.get("id")) if action != "create" else {}
        schedule_id = previous.get("id") or uuid4().hex
        if action == "delete":
            db.execute("DELETE FROM subscriptions WHERE id=?", (schedule_id,))
            return {"ok": True}
        if action == "toggle":
            if type(body.get("active")) is not bool:
                raise ValueError("Trạng thái lịch không hợp lệ.")
            db.execute("UPDATE subscriptions SET active=? WHERE id=?", (body["active"], schedule_id))
            return {"ok": True}
        owner = body.get("owner_email", previous.get("owner_email", user["email"]))
        if not isinstance(owner, str):
            raise ValueError("Người nhận không hợp lệ.")
        owner = owner.strip().casefold()
        if user["role"] != "admin" and owner != user["email"].casefold():
            raise PermissionError("Bạn chỉ có thể tạo lịch cho địa chỉ của mình.")
        if previous and owner != previous["owner_email"]:
            raise ValueError("Người nhận được chọn khi tạo lịch.")
        if owner not in enabled and not previous:
            raise ValueError("Chọn một Gmail đang bật trong Accounts.")
        name = clean_text(body.get("name", previous.get("name")), 100)
        filters = clean_filters(body.get("filters", previous.get("filters", {})))
        weekday = body.get("weekday", previous.get("weekday", 0))
        clock = body.get("time", previous.get("time", "11:00"))
        maximum = body.get("max_items", previous.get("max_items", 20))
        send_empty = body.get("send_empty", previous.get("send_empty", True))
        if (type(weekday) is not int or not 0 <= weekday <= 6 or not isinstance(clock, str)
                or not re.fullmatch(r"(?:[01]\d|2[0-3]):(?:00|30)", clock)
                or type(maximum) is not int or not 1 <= maximum <= 30 or type(send_empty) is not bool):
            raise ValueError("Chọn ngày, giờ theo mốc 30 phút và giới hạn 1–30 tin.")
        if action == "create":
            count = db.execute("SELECT COUNT(*) FROM subscriptions WHERE owner_email=?", (owner,)).fetchone()[0]
            if count >= LIMIT:
                raise ValueError(f"Mỗi người nhận có tối đa {LIMIT} lịch.")
            db.execute("INSERT INTO subscriptions VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
                       (schedule_id, owner, name, json.dumps(filters, ensure_ascii=False), weekday, clock,
                        maximum, send_empty, (now or datetime.now(VN)).isoformat()))
        else:
            db.execute("UPDATE subscriptions SET name=?, filters=?, weekday=?, time=?, max_items=?, send_empty=? WHERE id=?",
                       (name, json.dumps(filters, ensure_ascii=False), weekday, clock, maximum, send_empty, schedule_id))
            db.execute("DELETE FROM subscription_runs WHERE sub_id=? AND status IN ('pending','retry')",
                       (schedule_id,))
        return read_subscription(db.execute("SELECT * FROM subscriptions WHERE id=?", (schedule_id,)).fetchone())


def report_rows(week):
    try:
        _, kind = data.week_folder(str(week))
    except FileNotFoundError:
        return None
    return data.bundle(str(week))["stories"] if kind == "official" else None


def matching_rows(stories, filters):
    def score(story):
        evidence = story.get("evidence") or {}
        return (evidence.get("scores") or {}).get("S", evidence.get("usefulness") or 0)

    return sorted((s for s in stories if matches(s, filters)), key=score, reverse=True)


def preview(body):
    filters = clean_filters(body.get("filters", {}))
    week = body.get("week")
    if week is None:
        week = next((w["monday"] for w in data.weeks() if w["kind"] == "official"), None)
    elif not isinstance(week, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", week):
        raise ValueError("Tuần báo cáo không hợp lệ.")
    rows = report_rows(date.fromisoformat(week)) if week else None
    if rows is None:
        return dict(week=week, available=False, matched=0, stories=[])
    picked = matching_rows(rows, filters)
    return dict(week=week, available=True, matched=len(picked), stories=[digest_item(s) for s in picked[:5]])


def history(user, schedule_id):
    with closing(connect()) as db:
        own(db, user, schedule_id)
        return [dict(r, items=json.loads(r["items"])) for r in db.execute(
            "SELECT period_key, matched, items, status, finished_at FROM subscription_runs WHERE sub_id=? "
            "ORDER BY period_key DESC LIMIT 26", (schedule_id,))]


def filters_label(filters):
    options = filter_options()
    parts = []
    for key, values in filters.items():
        if isinstance(values, list):
            value = ", ".join(options.get(key, {}).get(v, v) for v in values)
        else:
            value = "Có" if values is True else str(values)
        parts.append(f"{FILTER_LABELS[key]}: {value}")
    return " · ".join(parts) or "Tất cả tin đã xử lý"


def digest_item(story):
    level = (story.get("evidence") or {}).get("usefulness")
    url = story.get("url") or ""
    try:
        if urlsplit(url).scheme not in ("https", "http"):
            url = ""
    except ValueError:
        url = ""
    return dict(id=story["id"], member_ids=story.get("member_ids") or [story["id"]],
                title=story["title"], summary=story.get("summary") or data.MISSING, country=story.get("country"),
                platforms=story.get("platforms") or [], level=level, url=url)


def public_base_url():
    """Dashboard origin for links in emails: the Google callback's origin, else the local dashboard."""
    import dashboard_auth

    configured = urlsplit(dashboard_auth._env().get("BC53_DASHBOARD_OAUTH_REDIRECT_URI", ""))
    if configured.scheme == "https" and configured.hostname:
        return f"https://{configured.netloc}"
    return "http://localhost:8768"


def compose(week, sections, base_url=None, test=False):
    end = date.fromisoformat(week) + timedelta(days=6)
    prefix = "[MediReport] Thử lịch" if test else "[MediReport] Lịch theo dõi"
    label = sections[0]["name"] if len(sections) == 1 else f"{len(sections)} lịch"
    period = f"{date.fromisoformat(week):%d/%m}–{end:%d/%m/%Y}"
    email = EmailMessage()
    email["Subject"] = f'{prefix} · {label} · {period}'
    lines = [f"Kỳ {period}"]
    for section in sections:
        lines += ["", section["name"], filters_label(section["filters"])]
        if not section["items"]:
            lines.append("Không có tin mới khớp bộ lọc." if not section["matched"]
                         else "Kỳ này đã đạt giới hạn số tin trong email.")
        for i, item in enumerate(section["items"], 1):
            meta = [item["country"], ", ".join(item["platforms"])]
            if item["level"] is not None:
                meta.append(f"Hữu ích {item['level']:.2f}/3")
            lines.extend(("", f"{i}. {item['title']}", " · ".join(filter(None, meta)), item["summary"], item["url"]))
        page = f"{base_url or public_base_url()}/#/subscriptions?id={section['id']}"
        lines.extend(("", f"Sửa lịch: {page}", f"Tắt lịch: {page}&action=disable"))
    email.set_content("\n".join(lines))
    return email


def due_occurrence(schedule, now):
    today = now.astimezone(VN).date()
    day = today - timedelta(days=(today.weekday() - schedule["weekday"]) % 7)
    due = datetime.combine(day, time.fromisoformat(schedule["time"]), VN)
    if due > now:
        due -= timedelta(days=7)
    if due < datetime.fromisoformat(schedule["created_at"]):
        return None
    return due


def previous_week(due):
    return due.date() - timedelta(days=due.weekday() + 7)


def local_now(now):
    return (now or datetime.now(VN)).astimezone(VN)


def queue_due(now):
    """Persist the batch and its stories before any attempt to send."""
    enabled = enabled_recipients()
    with closing(connect()) as db:
        active = [read_subscription(r) for r in db.execute("SELECT * FROM subscriptions WHERE active=1 ORDER BY id")]
        groups = defaultdict(list)
        for schedule in active:
            due = due_occurrence(schedule, now)
            if due and schedule["owner_email"] in enabled:
                groups[schedule["owner_email"], due].append(schedule)
        reports = {}
        for (owner, due), schedules in sorted(groups.items()):
            week = previous_week(due)
            if week not in reports:
                reports[week] = report_rows(week)
            if reports[week] is None:
                continue
            period = str(week)
            with db:
                db.execute("BEGIN IMMEDIATE")
                sections = []
                for candidate in schedules:
                    current = db.execute("SELECT * FROM subscriptions WHERE id=? AND active=1",
                                         (candidate["id"],)).fetchone()
                    if current is None:
                        continue
                    schedule = read_subscription(current)
                    sid = schedule["id"]
                    if due_occurrence(schedule, now) != due or db.execute(
                            "SELECT 1 FROM subscription_runs WHERE sub_id=? AND period_key=?",
                            (sid, period)).fetchone():
                        continue
                    seen = {r[0] for r in db.execute("SELECT item_id FROM subscription_items WHERE sub_id=?", (sid,))}
                    picked = [digest_item(s) for s in matching_rows(reports[week], schedule["filters"])
                              if not seen.intersection(s.get("member_ids") or [s["id"]])]
                    if not picked and not schedule["send_empty"]:
                        db.execute("INSERT INTO subscription_runs VALUES (?, ?, 0, '[]', 'empty', NULL, ?)",
                                   (sid, period, now.isoformat()))
                        continue
                    sections.append((schedule, picked))
                if not sections:
                    continue
                batch_id = f"digest-{uuid4().hex}"
                db.execute("INSERT INTO digest_batches VALUES (?, ?, 'pending', NULL)", (batch_id, owner))
                # Share the per-email limit when several schedules are due together.
                chosen = [[] for _ in sections]
                budget = 30
                for i in range(30):
                    for j, (schedule, picked) in enumerate(sections):
                        if budget and i < min(schedule["max_items"], len(picked)):
                            chosen[j].append(picked[i])
                            budget -= 1
                for (schedule, picked), items in zip(sections, chosen):
                    db.execute("INSERT INTO subscription_runs VALUES (?, ?, ?, ?, 'pending', ?, NULL)",
                               (schedule["id"], period, len(picked), json.dumps(items, ensure_ascii=False), batch_id))


def send_mail(batch_id, owner, message):
    from report_operations import deliver

    try:
        states = deliver(batch_id, message.as_bytes(), (), record_published=False, only=owner, sender_test=batch_id.startswith("digest-test-"))
    except ValueError:
        from report_operations import delivery_states
        return delivery_states(batch_id).get(owner, "failed")
    return states.get(owner, "failed")


def finish_batch(db, batch_id, status, now):
    db.execute("UPDATE digest_batches SET status=? WHERE id=?", (status, batch_id))
    runs = db.execute(
        "SELECT sub_id, items FROM subscription_runs WHERE batch_id=? AND status IN ('pending','sending','unknown')",
        (batch_id,)).fetchall()
    for run in runs:
        if status == "sent":
            ids = {mid for item in json.loads(run["items"]) for mid in item["member_ids"]}
            db.executemany("INSERT OR IGNORE INTO subscription_items VALUES (?, ?)",
                           [(run["sub_id"], mid) for mid in ids])
        db.execute("UPDATE subscription_runs SET status=?, finished_at=? WHERE sub_id=? AND batch_id=?",
                   (status, now.isoformat(), run["sub_id"], batch_id))


def reconcile_confirmed(db, now):
    # After a process interruption, the transport ledger may already have a confirmed send.
    from report_operations import delivery_states

    for batch_id, owner in db.execute("SELECT id, owner_email FROM digest_batches WHERE status IN ('sending', 'unknown')"):
        if delivery_states(batch_id).get(owner) == "sent":
            with db:
                finish_batch(db, batch_id, "sent", now)


def dispatch(now=None, send=send_mail):
    now = local_now(now)
    day = str(now.date())
    results = []
    with closing(connect()) as db:
        if send is send_mail:
            reconcile_confirmed(db, now)
        queue_due(now)
        pending = db.execute("SELECT id, owner_email FROM digest_batches WHERE status='pending' ORDER BY rowid").fetchall()
        for batch_id, owner in pending:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT status FROM digest_batches WHERE id=?", (batch_id,)).fetchone()[0] != "pending":
                    continue
                if owner not in enabled_recipients():
                    continue
                used = db.execute(
                    "SELECT COUNT(*) FROM digest_batches WHERE owner_email=? AND attempt_day=? "
                    "AND status IN ('sending','unknown','sent')", (owner, day)).fetchone()[0]
                if used >= 2:
                    continue
                rows = db.execute(
                    "SELECT r.*, s.name, s.filters, s.active, s.weekday, s.time, s.created_at FROM subscription_runs r "
                    "JOIN subscriptions s ON r.sub_id=s.id WHERE r.batch_id=? AND r.status IN ('pending','retry')",
                    (batch_id,)).fetchall()
                sections = []
                for row in rows:
                    due = due_occurrence(row, now)
                    if not row["active"] or not due or str(previous_week(due)) != row["period_key"]:
                        db.execute("UPDATE subscription_runs SET status='paused', finished_at=? "
                                   "WHERE sub_id=? AND batch_id=?", (now.isoformat(), row["sub_id"], batch_id))
                        continue
                    sections.append(dict(id=row["sub_id"], name=row["name"], filters=json.loads(row["filters"]),
                                         items=json.loads(row["items"]), matched=row["matched"]))
                if not sections:
                    finish_batch(db, batch_id, "paused", now)
                    continue
                message = compose(rows[0]["period_key"], sections)
                db.execute("UPDATE digest_batches SET status='sending', attempt_day=? WHERE id=?", (day, batch_id))
                db.execute("UPDATE subscription_runs SET status='sending' WHERE batch_id=? AND status IN ('pending','retry')",
                           (batch_id,))
            try:
                status = send(batch_id, owner, message)
            except Exception:
                status = "unknown"
            if status not in ("sent", "failed", "unknown"):
                status = "unknown"
            with db:
                if status == "failed":
                    db.execute("UPDATE digest_batches SET status='pending' WHERE id=?", (batch_id,))
                    db.execute("UPDATE subscription_runs SET status='retry', finished_at=? "
                               "WHERE batch_id=? AND status='sending'", (now.isoformat(), batch_id))
                else:
                    finish_batch(db, batch_id, status, now)
            results.append(status)
    return results


def send_test(user, schedule_id, send=send_mail):
    with closing(connect()) as db:
        schedule = own(db, user, schedule_id)
    from report_operations import sender_address
    recipient = (user["email"] if user["role"] == "staff" else sender_address()).casefold()
    result = preview({"filters": schedule["filters"]})
    if not result["available"]:
        raise ValueError("Chưa có báo cáo tuần để gửi thử.")
    section = dict(schedule, items=result["stories"][:schedule["max_items"]], matched=result["matched"])
    if send(f"digest-test-{uuid4().hex}", recipient, compose(result["week"], [section], test=True)) != "sent":
        raise ValueError("Gmail chưa xác nhận gửi thư thử. Kiểm tra hộp thư Đã gửi trước khi thử lại.")
    return {"ok": True}


def notifications(user, now=None):
    if not DATABASE.is_file():
        return []
    cutoff = (local_now(now) - timedelta(days=7)).isoformat()
    is_admin = user["role"] == "admin"
    sql = """SELECT r.sub_id, r.period_key, r.items, r.status, s.name
             FROM subscription_runs r JOIN subscriptions s ON r.sub_id=s.id
             WHERE r.status IN ('sent','unknown','sending','retry')
             AND (r.finished_at >= ? OR r.status='sending')"""
    args = [cutoff]
    if not is_admin:
        sql += " AND s.owner_email=? AND r.status='sent'"
        args.append(user["email"].casefold())
    alerts = []
    with closing(connect()) as db:
        for row in db.execute(sql + " ORDER BY r.finished_at DESC LIMIT 30", args):
            count = len(json.loads(row["items"]))
            sent = row["status"] == "sent"
            if sent and not count:
                continue
            if sent:
                title = f"{row['name']} có {count} tin mới"
                reason = f"Email lịch cho tuần {row['period_key']} đã gửi."
            else:
                title = f"Kiểm tra lượt gửi: {row['name']}"
                reason = ("Gmail chưa xác nhận gửi. Hệ thống sẽ thử lại." if row["status"] == "retry"
                          else "Kết quả gửi chưa rõ. Kiểm tra hộp thư Đã gửi.")
            alerts.append(dict(level="good" if sent else "warn", where=title, why=reason,
                               link=dict(page="subscriptions", params=dict(id=row["sub_id"], view="runs"))))
    return alerts


def export_run(user, schedule_id, period):
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    with closing(connect()) as db:
        own(db, user, schedule_id)
        row = db.execute(
            "SELECT items FROM subscription_runs WHERE sub_id=? AND period_key=? AND status='sent'",
            (schedule_id, period)).fetchone()
    if row is None:
        raise FileNotFoundError(period)
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Tin theo dõi")
    sheet.append(["Tiêu đề", "Quốc gia", "Nền tảng", "Mức hữu ích", "Tóm tắt", "Link gốc"])
    for item in json.loads(row["items"]):
        values = [item["title"], item["country"], ", ".join(item["platforms"]), item["level"],
                  item["summary"], item["url"]]
        cells = []
        for value in values:
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["dispatch"])
    args = parser.parse_args()
    import telemetry

    telemetry.configure()
    with telemetry.run("medireport-watchlist-dispatch"):
        telemetry.stage("Xử lý lịch theo dõi")
        results = dispatch()
        counts = {status: results.count(status) for status in sorted(set(results))}
        telemetry.stage("Kết quả gửi", **counts)
    print(json.dumps(counts))
    return 1 if set(results) & {"failed", "unknown"} else 0


if __name__ == "__main__":
    raise SystemExit(main())

