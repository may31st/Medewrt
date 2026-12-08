"""Lớp truy cập dữ liệu (giai đoạn A của kế hoạch PostgreSQL, docs/PostgreSQL Migration Plan 2026-12-03.md).

Mọi module mở cơ sở dữ liệu qua đây, không gọi `sqlite3.connect` trực tiếp. Backend chọn bằng MEDIREPORT_DB:

- `sqlite` (mặc định, đang chạy trên Lightsail): trả về đúng `sqlite3.Connection`, hành vi như trước giai đoạn A.
- `postgres` (giai đoạn C, chỉ dùng cục bộ và CI cho tới giai đoạn G): tên miền, hoặc đường dẫn trùng file của một miền,
  mở schema PostgreSQL tương ứng (MEDIREPORT_DATABASE_URL trong .env). Mọi file SQLite khác (ảnh chụp tuần, bản sao,
  DB tạm của test) vẫn mở bằng SQLite (X2). Kết nối PostgreSQL được bọc để giữ đúng ngữ nghĩa sqlite3 (X11, X16, X17):
  `with db:` chỉ commit/rollback; giao dịch tự mở trước INSERT/UPDATE/DELETE/REPLACE như sqlite3; hàng đọc được theo
  tên lẫn chỉ số; lỗi là lớp con của lỗi sqlite3 nên `except sqlite3.Error` cũ vẫn bắt được; Decimal thành int/float.

    db = store.connect("collection")                 # tên miền -> data/collection.sqlite3
    db = store.connect(path, readonly=True)          # một file bất kỳ, ví dụ ảnh chụp tuần (kho lưu trữ chỉ đọc)
    store.upsert_sql("meta", ("k", "v"), ("k",))     # INSERT ... ON CONFLICT(k) DO UPDATE SET v=excluded.v

SQL trong các module viết theo dạng cả SQLite lẫn PostgreSQL đều hiểu: `ON CONFLICT` thay `INSERT OR REPLACE/IGNORE`,
không dùng `GLOB`, `json_extract`, `pragma` ngoài store. Placeholder vẫn là `?`; `translate()` đổi sang `%s` cho
psycopg mà không đụng tới `?` và `%` nằm trong chuỗi (X11)."""
import functools
import os
import re
import sqlite3
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# Tên miền -> file SQLite, tương đối với data/ (cố định; sqlite_to_pg dùng để tìm file trong một bản sao).
FILES = {
    "collection": "collection.sqlite3",
    "delivery": "delivery.sqlite3",
    "subscriptions": "subscriptions.sqlite3",
    "auth": "auth.sqlite3",
    "kite": "chat/index.sqlite3",
    "kite_jev": "chat/jev_cache.sqlite3",
    "kite_history": "chat/history.sqlite3",
    "watch": "watch.sqlite3",                 # Theo dõi đối thủ (04/12), migration 0007
    "story_review": "story_review.sqlite3",   # duyệt cờ của Kiểm tra (06/12), migration 0007
}
# Tên miền -> file SQLite hiện tại (test có thể trỏ sang chỗ khác). Với PostgreSQL mỗi miền là một schema (SCHEMAS).
DATABASES = {name: DATA / rel for name, rel in FILES.items()}

# Tên miền -> schema PostgreSQL (migrations/postgres/0001_schemas.sql).
SCHEMAS = {"collection": "collection", "delivery": "delivery", "subscriptions": "app", "auth": "app",
           "kite": "kite", "kite_jev": "kite", "kite_history": "kite", "watch": "watch", "story_review": "review"}

# Lỗi chung cho mọi backend (X16): các lớp của sqlite3. Lỗi PostgreSQL được đổi sang lớp con của chúng (_pg_error).
DatabaseError = sqlite3.Error
OperationalError = sqlite3.OperationalError
IntegrityError = sqlite3.IntegrityError
Row = sqlite3.Row


class PgError(sqlite3.DatabaseError):
    """Lỗi PostgreSQL không thuộc hai nhóm dưới. `sqlstate` giữ mã lỗi gốc."""
    sqlstate = None


class PgOperationalError(sqlite3.OperationalError):
    """Thiếu bảng/cột, ghi vào kết nối chỉ đọc, chờ khóa quá hạn, mất kết nối (sqlite3 cũng báo OperationalError)."""
    sqlstate = None


class PgIntegrityError(sqlite3.IntegrityError):
    """Vi phạm khóa chính, khóa ngoại, NOT NULL, CHECK."""
    sqlstate = None


def _dotenv(name):
    """Giá trị của `name` trong .env của repo, hoặc ''."""
    if (ROOT / ".env").exists():
        for line in (ROOT / ".env").read_text(encoding="utf-8-sig").split("\n"):
            key, sep, rest = line.partition("=")
            if sep and key.strip() == name:
                return rest.strip()
    return ""


def backend():
    """`sqlite` (mặc định) hoặc `postgres`: biến môi trường MEDIREPORT_DB, nếu không có thì dòng MEDIREPORT_DB của
    .env (08/12/2026, giai đoạn G: lệnh chạy tay và unit systemd cùng một backend, không ai ghi lén vào SQLite cũ)."""
    value = (os.environ.get("MEDIREPORT_DB") or _dotenv("MEDIREPORT_DB") or "sqlite").strip().lower() or "sqlite"
    if value not in ("sqlite", "postgres"):
        raise ValueError(f"MEDIREPORT_DB={value}: chỉ nhận sqlite hoặc postgres")
    return value


def database_url(name="MEDIREPORT_DATABASE_URL"):
    """Chuỗi kết nối PostgreSQL từ biến môi trường, nếu không có thì từ .env. Không in giá trị này ra log."""
    value = os.environ.get(name, "").strip() or _dotenv(name)
    if not value:
        raise RuntimeError(f"{name} chưa đặt (ghi trong .env)")
    return value


def domain_of(target):
    """Tên miền nếu `target` là tên miền hoặc đúng đường dẫn file của một miền; ngược lại None (file SQLite riêng)."""
    if isinstance(target, str) and target in DATABASES:
        return target
    if str(target) == ":memory:":
        return None
    path = Path(target).resolve()
    return next((name for name, file in DATABASES.items() if file.resolve() == path), None)


def path_of(target):
    """Tên miền trong DATABASES, hoặc một đường dẫn (str/Path, kể cả ':memory:')."""
    if isinstance(target, str) and target in DATABASES:
        return DATABASES[target]
    return target if str(target) == ":memory:" else Path(target)


def connect(target, *, readonly=False, rows=False, timeout=5.0, wal=False, foreign_keys=False,
            check_same_thread=True, create_dir=False):
    """Mở một kết nối. `readonly`: mở chỉ đọc (dashboard, ảnh chụp tuần). `rows`: hàng kiểu Row (tên và chỉ số).
    `wal`: bật WAL cho file (đọc trong lúc luồng khác ghi). `create_dir`: tạo thư mục cha nếu chưa có.
    Với MEDIREPORT_DB=postgres, một miền mở schema PostgreSQL; `timeout` thành lock_timeout, `wal`, `foreign_keys`,
    `check_same_thread`, `create_dir` không cần (khóa ngoại luôn bật)."""
    if backend() == "postgres" and domain_of(target):
        return pg_connect(SCHEMAS[domain_of(target)], readonly=readonly, rows=rows, timeout=timeout)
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


def snapshot(target, dest, schema=None, batch=5000, url=None):
    """Chụp toàn bộ một cơ sở dữ liệu ra file SQLite `dest` (ảnh chụp tuần, X2; đường quay lại SQLite, X13).
    SQLite: backup API, không khóa lâu file gốc. PostgreSQL (giai đoạn D): `schema` là DDL SQLite của miền (ví dụ
    collect.SCHEMA + taxonomy.SCHEMA); file mới dựng theo DDL đó, rồi mỗi bảng có trong DDL được chép từ schema
    PostgreSQL theo đúng các cột của file, trong một giao dịch đọc REPEATABLE READ (mọi bảng cùng một thời điểm).
    Kết quả đọc được như file cũ: dashboard và việc dựng lại tuần không phải đổi. `url`: đọc từ database này thay cho
    MEDIREPORT_DATABASE_URL, bất kể MEDIREPORT_DB (sqlite_to_pg.py dump, đường quay lại)."""
    from contextlib import closing
    if not ((url or backend() == "postgres") and domain_of(target)):
        with closing(connect(target, readonly=True)) as db, closing(sqlite3.connect(dest)) as out:
            db.backup(out)
        return Path(dest)
    if not schema:
        raise ValueError("snapshot từ PostgreSQL cần DDL SQLite của miền (tham số schema)")
    dest = Path(dest)
    dest.unlink(missing_ok=True)
    with closing(sqlite3.connect(dest)) as out,             closing(pg_connect(SCHEMAS[domain_of(target)], readonly=True, url=url)) as db:
        out.executescript(schema)
        # bảng ảo FTS5 (Kite, giai đoạn E) chép như bảng thường; bảng phụ của nó (fts_data, fts_idx...) SQLite tự dựng
        virtual = [name for (name,) in out.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                                   "AND sql LIKE 'CREATE VIRTUAL%'")]
        tables = [name for (name,) in out.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                                  "AND name NOT LIKE 'sqlite_%' ORDER BY name")
                  if not any(name.startswith(v + "_") for v in virtual)]
        db._raw.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        try:
            for table in tables:
                cols = [row[1] for row in out.execute(f'PRAGMA table_info("{table}")')]
                names = ", ".join(f'"{c}"' for c in cols)
                insert = f'INSERT INTO "{table}" ({names}) VALUES ({", ".join("?" * len(cols))})'
                with db._raw.cursor(name=f"snapshot_{table}") as cursor:  # đọc dần, không nạp cả bảng vào bộ nhớ
                    cursor.execute(f'SELECT {names} FROM "{table}" ORDER BY {", ".join(str(i + 1) for i in range(len(cols)))}')
                    while rows := cursor.fetchmany(batch):
                        out.executemany(insert, [tuple(plain(v) for v in row) for row in rows])
        finally:
            db._raw.execute("ROLLBACK")
        out.commit()
    return dest


def ensure_schema(db, ddl):
    """Tạo bảng của một module nếu chưa có. SQLite: chạy `ddl` như trước (CREATE ... IF NOT EXISTS). PostgreSQL:
    không làm gì, schema do migrations/postgres quản (X8); DDL SQLite của module vẫn là nguồn cho snapshot().
    Trả về True khi đã chạy DDL."""
    if isinstance(db, PgConnection):
        return False
    db.executescript(ddl)
    return True


def write_lock(db, name, wait=60.0):
    """Mở giao dịch ghi và giữ khóa `name` tới khi commit/rollback (X15): các tiến trình cùng ghi một chỗ chạy lần lượt,
    nên phép "đọc rồi quyết định ghi" (collect.save đọc last_hash) không đua nhau. SQLite: BEGIN IMMEDIATE (khóa ghi
    cả file ngay từ đầu, thay vì từ câu ghi đầu tiên; chờ theo `timeout` của connect). PostgreSQL: pg_advisory_xact_lock
    theo tên, chờ tối đa `wait` giây (chỉ trong giao dịch này): người giữ khóa giữ cả một lượt ghi, lâu hơn một câu,
    nên lock_timeout thường của kết nối (03/12: 5 giây, 6 tiến trình x 300 URL thì 3 tiến trình bị hủy) là quá ngắn.
    Nếu kết nối đang ở trong giao dịch thì không mở giao dịch mới (SQLite đã giữ khóa ghi từ câu ghi trước đó)."""
    if isinstance(db, PgConnection):
        if not db.in_transaction:
            db.execute("BEGIN")
        db.execute(f"SET LOCAL lock_timeout = '{int(wait * 1000)}ms'")
        db.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (name,))
    elif not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")


def exists(target):
    """Cơ sở dữ liệu đã có chưa. SQLite: file tồn tại. PostgreSQL: miền luôn có (schema tạo bằng migration).
    Thay cho `path.exists()` trong module ở giai đoạn D."""
    if backend() == "postgres" and domain_of(target):
        return True
    return str(target) == ":memory:" or Path(path_of(target)).exists()


def columns(db, table):
    """Tên các cột của một bảng (thay `PRAGMA table_info` trong module)."""
    if isinstance(db, PgConnection):
        return [r[0] for r in db.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = "
                                         "current_schema() AND table_name = ? ORDER BY ordinal_position", (table,))]
    return [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]


def identity(db):
    """Khóa nhận diện một cơ sở dữ liệu đang mở, dùng làm khóa bộ đệm (X4). SQLite: đường dẫn file."""
    if isinstance(db, PgConnection):
        return f"postgresql:{db.schema}"
    return str(db.execute("PRAGMA database_list").fetchone()[2])


def stamp(target):
    """Dấu thay đổi của một cơ sở dữ liệu cho bộ đệm dashboard (X3). SQLite: mtime của file và file -wal,
    đúng như `_mtime(db, db.with_suffix('.sqlite3-wal'))` trước đây. PostgreSQL: tổng số dòng đã thêm/sửa/xóa của
    schema theo pg_stat_user_tables (thống kê cập nhật trễ tối đa khoảng 1 giây sau mỗi giao dịch)."""
    if backend() == "postgres" and domain_of(target):
        from contextlib import closing
        with closing(connect(target, readonly=True)) as db:
            row = db.execute("SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0), count(*) "
                             "FROM pg_stat_user_tables WHERE schemaname = current_schema()").fetchone()
        return ("postgresql", *row)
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


@functools.lru_cache(maxsize=2048)  # câu SQL hầu hết là hằng; duyệt từng ký tự tốn ~0,25 ms mỗi lần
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
    if isinstance(value, bool):
        return int(value)  # SQLite không có kiểu bool: so sánh trong SELECT trả 0/1
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def clean_text(value):
    """Bỏ ký tự NUL: PostgreSQL `text` không nhận (X10). Giữ nguyên giá trị không phải chuỗi."""
    return value.replace("\x00", "") if isinstance(value, str) else value


# ---- PostgreSQL (giai đoạn C) ----

_IMPLICIT_BEGIN = re.compile(r"\s*(?:--[^\n]*\n\s*)*(INSERT|UPDATE|DELETE|REPLACE)\b", re.IGNORECASE)
# Câu điều khiển giao dịch của SQLite mà mã chạy thẳng (delivery.connect, subscriptions: BEGIN IMMEDIATE; collect: BEGIN).
_TX_CONTROL = re.compile(r"\s*(BEGIN(?:\s+(?:DEFERRED|IMMEDIATE|EXCLUSIVE))?|COMMIT|END|ROLLBACK)(?:\s+TRANSACTION)?\s*;?\s*$",
                         re.IGNORECASE)


def _pg_error(exc):
    """Đổi lỗi psycopg sang lớp con của lỗi sqlite3 tương ứng (X16), giữ mã lỗi gốc ở `sqlstate`."""
    import psycopg
    e = psycopg.errors
    if isinstance(exc, e.IntegrityError):
        cls = PgIntegrityError
    elif isinstance(exc, (psycopg.OperationalError, e.UndefinedTable, e.UndefinedColumn, e.UndefinedObject,
                          e.ReadOnlySqlTransaction, e.LockNotAvailable, e.QueryCanceled, e.InFailedSqlTransaction)):
        cls = PgOperationalError
    else:
        cls = PgError
    err = cls(str(exc).strip())
    err.sqlstate = getattr(exc, "sqlstate", None)
    return err


class PgRow(tuple):
    """Hàng đọc được theo chỉ số và theo tên (không phân biệt hoa thường), như sqlite3.Row; dict(row) cũng dùng được.
    Khác sqlite3: PostgreSQL hạ chữ hoa của alias không đặt trong nháy (`AS Value` thành `value`), nên alias viết thường."""

    def __new__(cls, names, index, values):
        row = super().__new__(cls, values)
        row._names, row._index = names, index
        return row

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                key = self._index[key.lower()]
            except KeyError:
                raise IndexError("No item with that key") from None
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._names)


def _row_factory(as_rows):
    def factory(cursor):
        names = [column.name for column in cursor.description or ()]
        index = {name.lower(): i for i, name in enumerate(names)}
        if as_rows:
            return lambda values: PgRow(names, index, [plain(v) for v in values])
        return lambda values: tuple(plain(v) for v in values)
    return factory


class PgCursor:
    """Phần giao diện cursor mà mã đang dùng: fetchone/fetchall/fetchmany, lặp, rowcount, description."""

    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def description(self):
        return self._cursor.description

    def _has_rows(self):
        return self._cursor.description is not None

    def fetchone(self):
        return self._cursor.fetchone() if self._has_rows() else None

    def fetchall(self):
        return self._cursor.fetchall() if self._has_rows() else []

    def fetchmany(self, size=1):
        return self._cursor.fetchmany(size) if self._has_rows() else []

    def __iter__(self):
        return iter(self.fetchall())

    def close(self):
        self._cursor.close()


def _values(params):
    """Tham số như sqlite3: True/False thành 1/0 (các cột cờ là INTEGER, không có BOOLEAN; 08/12/2026)."""
    return tuple(int(v) if isinstance(v, bool) else v for v in params)


class PgConnection:
    """Kết nối PostgreSQL với ngữ nghĩa của sqlite3 (chế độ mặc định, isolation_level=""): câu đọc và DDL chạy ngay
    (autocommit); INSERT/UPDATE/DELETE/REPLACE tự mở giao dịch, đóng bằng commit()/rollback() hoặc `with db:`;
    close() khi chưa commit thì bỏ thay đổi. Placeholder `?` được đổi bằng `translate`."""

    def __init__(self, raw, schema, rows):
        self._raw, self.schema, self._factory = raw, schema, _row_factory(rows)
        self.in_transaction = False
        self.total_changes = 0

    def _run(self, sql, params, many=False):
        control = _TX_CONTROL.match(sql)
        if control:  # BEGIN IMMEDIATE/EXCLUSIVE của SQLite khóa ghi ngay; PostgreSQL khóa theo dòng, BEGIN là đủ
            word = control.group(1).split()[0].upper()
            if word == "BEGIN":
                if self.in_transaction:
                    raise PgOperationalError("cannot start a transaction within a transaction")
                self._raw.execute("BEGIN")
                self.in_transaction = True
            elif word in ("COMMIT", "END"):
                self.commit()
            else:
                self.rollback()
            return PgCursor(self._raw.cursor())
        if not self.in_transaction and _IMPLICIT_BEGIN.match(sql):
            self._raw.execute("BEGIN")
            self.in_transaction = True
        cursor = self._raw.cursor(row_factory=self._factory)
        try:
            if many:
                cursor.executemany(translate(sql), [_values(p) for p in params])
            else:
                cursor.execute(translate(sql), _values(params))  # luôn truyền tuple: psycopg mới đổi %% thành %
        except Exception as exc:
            import psycopg
            if isinstance(exc, psycopg.Error):
                raise _pg_error(exc) from exc
            raise
        if cursor.description is None and cursor.rowcount > 0:
            self.total_changes += cursor.rowcount
        return PgCursor(cursor)

    def execute(self, sql, params=()):
        return self._run(sql, params)

    def executemany(self, sql, seq_of_params):
        return self._run(sql, seq_of_params, many=True)

    def executescript(self, script):
        """Như sqlite3: commit giao dịch đang mở rồi chạy cả đoạn (không placeholder, không đổi %)."""
        self.commit()
        try:
            self._raw.execute(script)
        except Exception as exc:
            import psycopg
            if isinstance(exc, psycopg.Error):
                raise _pg_error(exc) from exc
            raise
        return self

    def commit(self):
        if self.in_transaction:
            self.in_transaction = False
            try:
                self._raw.execute("COMMIT")
            except Exception as exc:
                import psycopg
                if isinstance(exc, psycopg.Error):
                    raise _pg_error(exc) from exc
                raise

    def rollback(self):
        if self.in_transaction:
            self.in_transaction = False
            self._raw.execute("ROLLBACK")

    def close(self):
        if not self._raw.closed:
            self.rollback()
            self._raw.close()

    def backup(self, *_args, **_kwargs):
        raise NotImplementedError("PostgreSQL không có backup() của sqlite3: dùng store.snapshot(miền, file, schema=DDL)")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


def pg_connect(schema, *, readonly=False, rows=False, timeout=5.0, url=None):
    """Mở một schema PostgreSQL. `readonly`: mọi giao dịch chỉ đọc (dashboard, kho lưu trữ)."""
    import psycopg
    from psycopg import sql
    try:
        raw = psycopg.connect(url or database_url(), autocommit=True, connect_timeout=10,
                              application_name="medireport")
        raw.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(schema)))
        raw.execute(sql.SQL("SET lock_timeout = {}").format(sql.Literal(f"{int(timeout * 1000)}ms")))
        if readonly:
            raw.execute("SET default_transaction_read_only = on")
    except psycopg.Error as exc:
        raise _pg_error(exc) from exc
    return PgConnection(raw, schema, rows)
