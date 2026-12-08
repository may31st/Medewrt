"""Kite conversation history (26/11/2026).

Kite stores each question and its full answer as JSON. The admin keeps the existing history.sqlite3 database.
Each staff account uses its own database under data/chat/history-staff and can only manage its conversations.
PostgreSQL (MEDIREPORT_DB=postgres, giai đoạn E): mọi tài khoản chung bảng kite.conversations, phân biệt bằng cột owner
('admin' hoặc sha256 email, đúng tên file cũ); đường dẫn vẫn là cách gọi tài khoản, mọi câu SQL lọc theo owner.

    python -X utf8 -B chat_history.py list           # danh sách hội thoại
    python -X utf8 -B chat_history.py delete <id>    # xoá một hội thoại
    python -X utf8 -B chat_history.py clear          # xoá toàn bộ lịch sử
"""
import hashlib
import json
import re
import sys
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import store

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
PATH = ROOT / "data" / "chat" / "history.sqlite3"
ID = re.compile(r"[0-9a-f]{32}")
OWNER = re.compile(r"[0-9a-f]{64}")  # sha256 email của nhân viên
ADMIN = "admin"
CONTEXT_TURNS = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, variant TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  state TEXT);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('user', 'bot')), text TEXT, item_title TEXT, data TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS messages_by_conversation ON messages(conversation_id, id);
"""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _target(path=None):
    """(đích mở bằng store.connect, owner). SQLite: mỗi file một tài khoản, owner None (không lọc). PostgreSQL:
    PATH -> owner 'admin', PATH/../history-staff/<sha256>.sqlite3 -> owner <sha256>, cùng miền kite_history.
    File khác (test, bản sao) vẫn là SQLite."""
    path = Path(path or PATH)
    if store.backend() == "postgres":
        # PATH và đường dẫn của miền (store.DATABASES, test có thể trỏ sang chỗ khác) đều là tài khoản admin; mọi
        # đường dẫn store.connect coi là miền kite_history đều phải có owner, không thì INSERT thiếu owner.
        homes = {Path(p).resolve() for p in (PATH, store.DATABASES["kite_history"])}
        if path.resolve() in homes:
            return "kite_history", ADMIN
        if path.parent.resolve() in {h.parent / "history-staff" for h in homes} and OWNER.fullmatch(path.stem) \
                and path.suffix == ".sqlite3":
            return "kite_history", path.stem
    return path, None


def _connect(path=None):
    """(kết nối, owner). owner None: không lọc theo tài khoản (SQLite, mỗi file một tài khoản)."""
    target, owner = _target(path)
    db = store.connect(target, timeout=30, rows=True, foreign_keys=True, create_dir=True)
    store.ensure_schema(db, SCHEMA)  # PostgreSQL: migrations/postgres/0005_kite.sql + 0006 (cột owner)
    return db, owner


def _mine(owner, alias=""):
    """Điều kiện lọc theo tài khoản (PostgreSQL) và tham số của nó; SQLite: không có."""
    return (f" AND {alias}owner = ?", (owner,)) if owner else ("", ())


def account_path(user):
    if user["role"] == "admin":
        return PATH
    email = (user.get("email") or "").strip().casefold()
    if user["role"] != "staff" or not email:
        raise PermissionError("Không xác định được tài khoản Kite.")
    key = hashlib.sha256(email.encode()).hexdigest()
    return PATH.parent / "history-staff" / f"{key}.sqlite3"


def owns_export(filename, path):
    # Read the JSON in Python: json_extract is SQLite-only (PostgreSQL plan, X19).
    db, owner = _connect(path)
    mine, args = _mine(owner, "c.")
    with closing(db):
        for (data,) in db.execute("SELECT m.data FROM messages m JOIN conversations c ON c.id = m.conversation_id "
                                  f"WHERE m.role = 'bot' AND m.data IS NOT NULL{mine}", args):
            try:
                export = (json.loads(data) or {}).get("export")
            except (ValueError, AttributeError):
                continue
            if isinstance(export, dict) and export.get("file") == filename:
                return True
        return False


def check_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("Mã hội thoại không hợp lệ.")
    return value


def _title(question):
    text = " ".join(question.split())
    return text if len(text) <= 80 else text[:79].rstrip() + "…"


def save_turn(conversation_id, question, answer, item_title=None, variant=None, path=None):
    """Append one question and its answer. A missing or unknown id starts a new conversation; returns the id."""
    now = _now()
    db, owner = _connect(path)
    mine, args = _mine(owner)
    with closing(db), db:
        if conversation_id:
            check_id(conversation_id)
            if not db.execute(f"SELECT 1 FROM conversations WHERE id = ?{mine}", (conversation_id, *args)).fetchone():
                conversation_id = None
        if not conversation_id:
            conversation_id = uuid.uuid4().hex
            if owner:
                db.execute("INSERT INTO conversations (id, title, variant, created_at, updated_at, owner) "
                           "VALUES (?, ?, ?, ?, ?, ?)", (conversation_id, _title(question), variant, now, now, owner))
            else:
                db.execute("INSERT INTO conversations (id, title, variant, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                           (conversation_id, _title(question), variant, now, now))
        db.execute("INSERT INTO messages (conversation_id, role, text, item_title, created_at) VALUES (?, 'user', ?, ?, ?)",
                   (conversation_id, question, item_title, now))
        db.execute("INSERT INTO messages (conversation_id, role, data, created_at) VALUES (?, 'bot', ?, ?)",
                   (conversation_id, json.dumps(answer, ensure_ascii=False), now))
        db.execute("UPDATE conversations SET updated_at = ?, variant = ?, state = coalesce(?, state) WHERE id = ?",
                   (now, variant, json.dumps(answer.get("state")) if answer.get("state") else None, conversation_id))
    return conversation_id


def routing_context(conversation_id, path=None):
    """Read the latest completed turns of the selected conversation for routing."""
    db, owner = _connect(path)
    mine, args = _mine(owner, "c.")
    with closing(db):
        rows = db.execute(f"""SELECT m.role, m.text, m.data, c.state FROM messages m
                             JOIN conversations c ON c.id = m.conversation_id
                             WHERE c.id = ?{mine} ORDER BY m.id DESC LIMIT ?""",
                          (check_id(conversation_id), *args, CONTEXT_TURNS * 2)).fetchall()
    state = json.loads(rows[0]["state"]) if rows and rows[0]["state"] else None
    turns = []
    for user, bot in zip(rows[1::2][::-1], rows[::2][::-1]):
        if user["role"] != "user" or bot["role"] != "bot":
            continue
        answer = json.loads(bot["data"])
        resolved = answer.get("interpreted") or {}
        turn = {"question": (user["text"] or "")[:600], "intent": answer.get("intent")}
        for key, value in {"notice": answer.get("notice"), "query": resolved.get("query"),
                           "summary": (answer.get("answer") or {}).get("summary")}.items():
            if isinstance(value, str) and value:
                turn[key] = value[:600]
        if answer.get("intent") in ("item_question", "explain_rank") and answer.get("refs"):  # 02/12/2026: cả giải thích xếp hạng
            reference = answer["refs"][0]
            turn["item_id"] = reference.get("id")
            if reference.get("week"):
                turn["item_week"] = reference["week"]
        turns.append(turn)
        if rows[0]["state"] is None and answer.get("state"):
            state = answer["state"]
    return state, turns


def list_conversations(path=None):
    db, owner = _connect(path)
    mine, args = _mine(owner, "c.")
    with closing(db):
        rows = db.execute(f"""SELECT c.id, c.title, c.variant, c.created_at, c.updated_at,
                                    (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id AND m.role = 'user') AS questions
                             FROM conversations c WHERE 1 = 1{mine} ORDER BY c.updated_at DESC, c.created_at DESC""",
                          args).fetchall()
    return dict(conversations=[dict(r) for r in rows])


def get_conversation(conversation_id, path=None):
    check_id(conversation_id)
    db, owner = _connect(path)
    mine, args = _mine(owner)
    with closing(db):
        c = db.execute(f"SELECT * FROM conversations WHERE id = ?{mine}", (conversation_id, *args)).fetchone()
        if not c:
            raise FileNotFoundError(conversation_id)
        msgs = db.execute("SELECT role, text, item_title, data, created_at FROM messages WHERE conversation_id = ? ORDER BY id",
                          (conversation_id,)).fetchall()
    return dict(id=c["id"], title=c["title"], variant=c["variant"], created_at=c["created_at"], updated_at=c["updated_at"],
                state=json.loads(c["state"]) if c["state"] else None,
                messages=[dict(role=m["role"], text=m["text"], item=m["item_title"], created_at=m["created_at"],
                               data=json.loads(m["data"]) if m["data"] else None) for m in msgs])


def delete_conversation(conversation_id, path=None):
    check_id(conversation_id)
    db, owner = _connect(path)
    mine, args = _mine(owner)
    with closing(db), db:
        gone = db.execute(f"DELETE FROM conversations WHERE id = ?{mine}", (conversation_id, *args)).rowcount
    if not gone:
        raise FileNotFoundError(conversation_id)
    return list_conversations(path)


def clear(path=None):
    db, owner = _connect(path)
    mine, args = _mine(owner)
    with closing(db), db:
        db.execute(f"DELETE FROM conversations WHERE 1 = 1{mine}", args)
    return list_conversations(path)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        for c in list_conversations()["conversations"]:
            print(f"{c['id']}  {c['updated_at']}  {c['questions']} câu  {c['title']}")
    elif cmd == "delete" and len(sys.argv) == 3:
        delete_conversation(sys.argv[2])
        print("Đã xoá.")
    elif cmd == "clear":
        if input("Bạn có chắc chắn muốn xoá toàn bộ lịch sử Kite? Gõ 'xoa' để xác nhận: ").strip().lower() == "xoa":
            clear()
            print("Đã xoá toàn bộ.")
        else:
            print("Đã huỷ.")
    else:
        print(__doc__)
