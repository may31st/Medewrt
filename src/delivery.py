"""Recipients and confirmed delivery history for BC53."""
import re
import unicodedata
from contextlib import closing
from pathlib import Path

import store
import url_blocklist

DATABASE = Path(__file__).resolve().parents[1] / "data" / "delivery.sqlite3"
GMAIL = re.compile(r"[a-z0-9._%+-]+@gmail\.com")
# Column titles that name the address column, most specific first.
EMAIL_HEADERS = ("gmail", "địa chỉ gmail", "gmail nhân viên", "email", "e-mail", "địa chỉ email",
                 "email nhân viên", "mail", "thư điện tử")


# DDL SQLite của miền delivery. PostgreSQL: migrations/postgres/0003_delivery.sql (store.ensure_schema bỏ qua).
SCHEMA = """
CREATE TABLE IF NOT EXISTS recipients(email TEXT PRIMARY KEY, enabled INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS deliveries(
    message_id TEXT PRIMARY KEY, sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS send_attempts(
    run_id TEXT NOT NULL, email TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(run_id, email)
);
CREATE TABLE IF NOT EXISTS published_items(item_id TEXT PRIMARY KEY);
-- 26/11/2026: tin đã gửi thuộc tuần nào. Thiếu bảng này thì dựng lại một tuần đã gửi sẽ loại chính tin của tuần đó
-- ("published_before"): tuần 16/11 dựng lại còn 4 tin. weekly_report.history_ids(exclude_week) đọc bảng này.
CREATE TABLE IF NOT EXISTS published_weeks(item_id TEXT NOT NULL, week TEXT NOT NULL, PRIMARY KEY(item_id, week));
"""


def connect(path):
    db = store.connect(path, create_dir=True)
    store.ensure_schema(db, f"BEGIN IMMEDIATE;{SCHEMA}COMMIT;")  # cả khối trong một giao dịch, như trước
    return db


def recipient_settings(path=None, *, email=None, enabled=None, remove=False, add=False):
    with closing(connect(path or DATABASE)) as db, db:
        if remove:
            db.execute("DELETE FROM recipients WHERE email=?", (email,))
        elif add:
            inserted = db.execute("INSERT INTO recipients VALUES (?, 1) ON CONFLICT DO NOTHING", (email,))
            if not inserted.rowcount:
                raise ValueError("Địa chỉ này đã có trong danh sách.")
        elif email is not None:
            db.execute("UPDATE recipients SET enabled=? WHERE email=?", (int(enabled), email))
        return [{"email": email, "enabled": bool(enabled)} for email, enabled in
                db.execute("SELECT email, enabled FROM recipients ORDER BY email")]


def _cell_email(cell):
    text = str(cell.value if cell.value is not None else "").strip()
    link = (cell.hyperlink.target or "") if cell.hyperlink else ""
    # What the sheet shows wins; Excel often keeps an old mailto: link after a cell is retyped.
    if "@" not in text and link.casefold().startswith("mailto:"):
        text = link.split("?")[0]
    return text[7:].strip() if text.casefold().startswith("mailto:") else text


def excel_emails(payload):
    """Cell texts that should be addresses, from every visible sheet of an uploaded .xlsx."""
    values = []
    with url_blocklist.open_excel(payload) as workbook:
        for sheet in workbook.worksheets:
            if sheet.sheet_state != "visible":
                continue
            rows = list(sheet.iter_rows(max_col=min(sheet.max_column, 100)))
            headings = []
            for number, row in enumerate(rows[:10]):
                for cell in row:
                    title = " ".join(unicodedata.normalize("NFC", str(cell.value or "")).casefold().split())
                    if title in EMAIL_HEADERS:
                        headings.append((EMAIL_HEADERS.index(title), number, cell.column))
            if headings:
                _, number, column = min(headings)
                found = [_cell_email(row[column - 1]) for row in rows[number + 1:]]
                values += [text for text in found if text]
                continue
            found = [(cell.column, text) for row in rows for cell in row if "@" in (text := _cell_email(cell))]
            if len({column for column, _ in found}) > 1:
                raise ValueError(f"Trang tính “{sheet.title}” có email ở nhiều cột. "
                                 "Hãy đặt tiêu đề “Gmail” cho cột cần nhập.")
            values += [text for _, text in found]
    if not values:
        raise ValueError("Tệp Excel chưa có địa chỉ Gmail để nhập.")
    return values


def import_recipients(values, path=None):
    """Adds the new Gmail addresses, switched on. Addresses already listed keep their on/off state."""
    added = duplicates = 0
    invalid = []
    with closing(connect(path or DATABASE)) as db, db:
        known = {email.casefold() for (email,) in db.execute("SELECT email FROM recipients")}
        for value in values:
            email = value.strip().lower()  # Google sign-in compares in lower case
            if not GMAIL.fullmatch(email):
                invalid.append(value[:80])
            elif email in known:
                duplicates += 1
            else:
                db.execute("INSERT INTO recipients VALUES (?, 1)", (email,))
                known.add(email)
                added += 1
    return dict(added=added, duplicates=duplicates, invalid=len(invalid), invalid_samples=invalid[:5])


def delivery_history(path=None, *, run_id=None):
    """Successful send times, optionally for one reporting period."""
    path = path or DATABASE
    if not store.exists(path):
        return []
    with closing(store.connect(path)) as db:
        if run_id is None:
            return [stamp for (stamp,) in db.execute("SELECT sent_at FROM deliveries ORDER BY sent_at")]
        # Same match as the former `message_id GLOB '<run_id.*@gmail.com>'`, done in Python (GLOB is SQLite-only).
        head, tail = f"<{run_id}.", "@gmail.com>"
        return [stamp for message_id, stamp in db.execute("SELECT message_id, sent_at FROM deliveries ORDER BY sent_at")
                if len(message_id) >= len(head) + len(tail) and message_id.startswith(head) and message_id.endswith(tail)]
