"""Lớp truy cập dữ liệu (giai đoạn A của kế hoạch PostgreSQL, docs/PostgreSQL Migration Plan 2026-12-03.md).

Mọi module mở cơ sở dữ liệu qua đây, không gọi `sqlite3.connect` trực tiếp. Giai đoạn A vẫn chạy SQLite và trả về
đúng `sqlite3.Connection`, nên hành vi không đổi: `with db:` chỉ commit/rollback, `sqlite3.Row` đọc được cả theo tên
lẫn theo chỉ số, lỗi vẫn là `sqlite3.Error`. Giai đoạn C thêm backend PostgreSQL sau cùng các hàm này.

    db = store.connect("collection")                 # tên miền -> data/collection.sqlite3
    db = store.connect(path, readonly=True)          # một file bất kỳ, ví dụ ảnh chụp tuần (kho lưu trữ chỉ đọc)
    store.upsert_sql("meta", ("k", "v"), ("k",))     # INSERT ... ON CONFLICT(k) DO UPDATE SET v=excluded.v

SQL trong các module viết theo dạng cả SQLite lẫn PostgreSQL đều hiểu: `ON CONFLICT` thay `INSERT OR REPLACE/IGNORE`,
không dùng `GLOB`, `json_extract`, `pragma` ngoài store. Placeholder vẫn là `?`; `translate()` đổi sang `%s` cho
psycopg mà không đụng tới `?` và `%` nằm trong chuỗi (X11)."""
import os
import sqlite3
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# Tên miền -> file SQLite hiện tại. Giai đoạn D: mỗi tên là một schema PostgreSQL.
DATABASES = {
    "collection": DATA / "collection.sqlite3",
    "delivery": DATA / "delivery.sqlite3",
    "subscriptions": DATA / "subscriptions.sqlite3",
    "auth": DATA / "auth.sqlite3",
    "kite": DATA / "chat" / "index.sqlite3",
    "kite_jev": DATA / "chat" / "jev_cache.sqlite3",
    "kite_history": DATA / "chat" / "history.sqlite3",
}

# Lỗi chung cho mọi backend (X16). Giai đoạn A: đúng các lớp của sqlite3, nên `except sqlite3.Error` cũ vẫn bắt được.
DatabaseError = sqlite3.Error
OperationalError = sqlite3.OperationalError
IntegrityError = sqlite3.IntegrityError
Row = sqlite3.Row


def backend():
    """`sqlite` (mặc định) hoặc `postgres` (từ giai đoạn C, biến môi trường MEDIREPORT_DB)."""
    value = os.environ.get("MEDIREPORT_DB", "sqlite").strip().lower() or "sqlite"
    if value != "sqlite":
        raise NotImplementedError(f"MEDIREPORT_DB={value}: chỉ có backend sqlite trước giai đoạn C")
    return value


def path_of(target):
    """Tên miền trong DATABASES, hoặc một đường dẫn (str/Path, kể cả ':memory:')."""
    if isinstance(target, str) and target in DATABASES:
        return DATABASES[target]
    return target if str(target) == ":memory:" else Path(target)


def connect(target, *, readonly=False, rows=False, timeout=5.0, wal=False, foreign_keys=False,
            check_same_thread=True, create_dir=False):
    """Mở một kết nối. `readonly`: mở chỉ đọc (dashboard, ảnh chụp tuần). `rows`: hàng kiểu Row (tên và chỉ số).
    `wal`: bật WAL cho file (đọc trong lúc luồng khác ghi). `create_dir`: tạo thư mục cha nếu chưa có."""
    backend()
    path = path_of(target)
    if create_dir and path != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    if readonly:
        db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=timeout,
                             check_same_thread=check_same_thread)
    else:
        db = sqlite3.connect(path, timeout=timeout, check_same_thread=check_same_thread)
    if rows:
        db.row_factory = sqlite3.Row
    if foreign_keys:
        db.execute("PRAGMA foreign_keys = ON")
    if wal and str(path) != ":memory:":
        db.execute("PRAGMA journal_mode=WAL")
    return db


def snapshot(target, dest):
    """Chụp toàn bộ một cơ sở dữ liệu ra file SQLite `dest` (ảnh chụp tuần, X2). SQLite: backup API, không khóa lâu
    file gốc. Giai đoạn D: xuất từ PostgreSQL ra cùng dạng file để dashboard và việc dựng lại tuần đọc như cũ."""
    from contextlib import closing
    with closing(connect(target, readonly=True)) as db, closing(sqlite3.connect(dest)) as out:
        db.backup(out)
    return Path(dest)


def columns(db, table):
    """Tên các cột của một bảng (thay `PRAGMA table_info` trong module)."""
    return [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]


def identity(db):
    """Khóa nhận diện một cơ sở dữ liệu đang mở, dùng làm khóa bộ đệm (X4). SQLite: đường dẫn file."""
    return str(db.execute("PRAGMA database_list").fetchone()[2])


def stamp(target):
    """Dấu thay đổi của một cơ sở dữ liệu cho bộ đệm dashboard (X3). SQLite: mtime của file và file -wal,
    đúng như `_mtime(db, db.with_suffix('.sqlite3-wal'))` trước đây."""
    path = Path(path_of(target))
    wal = path.with_name(path.name + "-wal")
    return tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in (path, wal))


def upsert_sql(table, cols, key):
    """INSERT dạng chung cho SQLite (>= 3.24) và PostgreSQL. Thay `INSERT OR REPLACE` khi bảng chỉ có một ràng buộc
    duy nhất là `key` (khi đó hai cách cho cùng kết quả). Cột ngoài `key` được cập nhật; hết cột thì DO NOTHING."""
    cols, key = tuple(cols), tuple(key)
    if not set(key) <= set(cols):
        raise ValueError(f"key {key} not in columns {cols}")
    rest = [c for c in cols if c not in key]
    action = "DO UPDATE SET " + ", ".join(f"{c}=excluded.{c}" for c in rest) if rest else "DO NOTHING"
    return (f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
            f"ON CONFLICT({', '.join(key)}) {action}")


def translate(sql):
    """Đổi placeholder `?` sang `%s` và nhân đôi `%` cho psycopg, bỏ qua mọi thứ nằm trong '...' và "..." (X11).
    Ví dụ: `url LIKE 'watch?v=%' AND id=?` -> `url LIKE 'watch?v=%%' AND id=%s`."""
    out, quote, i = [], None, 0
    while i < len(sql):
        ch = sql[i]
        if quote:
            out.append("%%" if ch == "%" else ch)
            if ch == quote:
                if i + 1 < len(sql) and sql[i + 1] == quote:  # '' hoặc "" là ký tự nháy nằm trong chuỗi
                    out.append(quote)
                    i += 1
                else:
                    quote = None
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
        elif ch == "?":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    if quote:
        raise ValueError("unterminated string literal in SQL")
    return "".join(out)


def plain(value):
    """Giá trị trả về từ PostgreSQL đưa về kiểu SQLite vẫn trả (X17): Decimal -> int nếu nguyên, ngược lại float."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def clean_text(value):
    """Bỏ ký tự NUL: PostgreSQL `text` không nhận (X10). Giữ nguyên giá trị không phải chuỗi."""
    return value.replace("\x00", "") if isinstance(value, str) else value
