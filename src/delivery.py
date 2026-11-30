"""Recipients and confirmed delivery history for BC53."""
import sqlite3
from contextlib import closing
from pathlib import Path

DATABASE = Path(__file__).resolve().parents[1] / "data" / "delivery.sqlite3"


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS recipients(email TEXT PRIMARY KEY, enabled INTEGER NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS deliveries(
            message_id TEXT PRIMARY KEY, sent_at TEXT NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS send_attempts(
            run_id TEXT NOT NULL, email TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(run_id, email)
        )""")
        db.execute("CREATE TABLE IF NOT EXISTS published_items(item_id TEXT PRIMARY KEY)")
        # 26/11/2026: tin đã gửi thuộc tuần nào. Thiếu bảng này thì dựng lại một tuần đã gửi sẽ loại chính tin của tuần đó
        # ("published_before"): tuần 16/11 dựng lại còn 4 tin. weekly_report.history_ids(exclude_week) đọc bảng này.
        db.execute("CREATE TABLE IF NOT EXISTS published_weeks(item_id TEXT NOT NULL, week TEXT NOT NULL, PRIMARY KEY(item_id, week))")
    return db


def recipient_settings(path=None, *, email=None, enabled=None, remove=False, add=False):
    with closing(connect(path or DATABASE)) as db, db:
        if remove:
            db.execute("DELETE FROM recipients WHERE email=?", (email,))
        elif add:
            inserted = db.execute("INSERT OR IGNORE INTO recipients VALUES (?, 1)", (email,))
            if not inserted.rowcount:
                raise ValueError("Địa chỉ này đã có trong danh sách.")
        elif email is not None:
            db.execute("UPDATE recipients SET enabled=? WHERE email=?", (int(enabled), email))
        return [{"email": email, "enabled": bool(enabled)} for email, enabled in
                db.execute("SELECT email, enabled FROM recipients ORDER BY email")]


def delivery_history(path=None, *, run_id=None):
    """Successful send times, optionally for one reporting period."""
    path = path or DATABASE
    if not path.exists():
        return []
    with closing(sqlite3.connect(path)) as db:
        if run_id is None:
            rows = db.execute("SELECT sent_at FROM deliveries ORDER BY sent_at")
        else:
            rows = db.execute("SELECT sent_at FROM deliveries WHERE message_id GLOB ? ORDER BY sent_at",
                              (f"<{run_id}.*@gmail.com>",))
        return [stamp for (stamp,) in rows]
