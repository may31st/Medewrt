"""Hợp đồng của store trên cả hai backend (giai đoạn C): cùng một đoạn mã cho cùng kết quả trên SQLite và PostgreSQL.

Phần PostgreSQL cần MEDIREPORT_TEST_DATABASE_URL (biến môi trường hoặc .env) trỏ tới một máy chủ có quyền CREATE DATABASE;
mỗi lượt test tạo một database tạm có collation C.UTF-8 rồi xóa. Không có thì bỏ qua, trừ khi MEDIREPORT_REQUIRE_PG=1 (CI)."""
import json
import sqlite3
import uuid
from contextlib import closing

import pytest

import store

TABLES = """
CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE nums (id TEXT PRIMARY KEY, n INTEGER NOT NULL, x DOUBLE PRECISION);
CREATE TABLE parent (id TEXT PRIMARY KEY);
CREATE TABLE child (id TEXT PRIMARY KEY, parent_id TEXT NOT NULL REFERENCES parent(id));
CREATE TABLE attempts (run_id TEXT NOT NULL, email TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(run_id, email));
"""


@pytest.fixture(params=["sqlite", "postgres"])
def opener(request, tmp_path):
    """opener(rows=False, readonly=False) mở một không gian trống có các bảng TABLES; gọi lại để có kết nối thứ hai."""
    if request.param == "sqlite":
        path = tmp_path / "contract.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.executescript(TABLES.replace("DOUBLE PRECISION", "REAL"))

        def open_sqlite(rows=False, readonly=False, timeout=5.0):
            return store.connect(path, rows=rows, readonly=readonly, foreign_keys=True, timeout=timeout)
        open_sqlite.backend = "sqlite"
        yield open_sqlite
        return
    url = request.getfixturevalue("pg_url")
    schema = f"t_{uuid.uuid4().hex[:12]}"
    with closing(store.pg_connect("public", url=url)) as db:
        db.executescript(f'CREATE SCHEMA "{schema}"; SET search_path TO "{schema}"; {TABLES}')

    def open_pg(rows=False, readonly=False, timeout=5.0):
        return store.pg_connect(schema, rows=rows, readonly=readonly, timeout=timeout, url=url)
    open_pg.backend = "postgres"
    yield open_pg
    with closing(store.pg_connect("public", url=url)) as db:
        db.executescript(f'DROP SCHEMA "{schema}" CASCADE')


def test_with_block_commits_and_keeps_connection_open(opener):
    with closing(opener()) as db:
        with db:
            db.execute("INSERT INTO meta VALUES (?, ?)", ("a", "1"))
        assert db.execute("SELECT v FROM meta WHERE k=?", ("a",)).fetchone() == ("1",)  # vẫn dùng được sau `with`
    with closing(opener()) as other:
        assert other.execute("SELECT count(*) FROM meta").fetchone()[0] == 1


def test_exception_in_with_block_rolls_back(opener):
    with closing(opener()) as db:
        with pytest.raises(RuntimeError):
            with db:
                db.execute("INSERT INTO meta VALUES (?, ?)", ("a", "1"))
                raise RuntimeError("stop")
        assert db.execute("SELECT count(*) FROM meta").fetchone()[0] == 0


def test_uncommitted_write_is_private_and_lost_on_close(opener):
    db = opener()
    db.execute("INSERT INTO meta VALUES (?, ?)", ("a", "1"))  # giao dịch tự mở, như sqlite3
    assert db.in_transaction
    with closing(opener()) as other:
        assert other.execute("SELECT count(*) FROM meta").fetchone()[0] == 0
    db.close()
    with closing(opener()) as other:
        assert other.execute("SELECT count(*) FROM meta").fetchone()[0] == 0


def test_reads_do_not_open_a_transaction(opener):
    with closing(opener()) as db:
        db.execute("SELECT count(*) FROM meta").fetchone()
        assert not db.in_transaction


def test_rows_by_name_and_index(opener):
    with closing(opener()) as db, db:
        db.execute("INSERT INTO meta VALUES (?, ?)", ("a", "1"))
    with closing(opener(rows=True)) as db:
        # Alias SQL viết thường: PostgreSQL hạ chữ hoa của tên không đặt trong nháy, sqlite3 thì giữ nguyên.
        row = db.execute("SELECT k, v AS value FROM meta").fetchone()
        assert (row[0], row["k"], row["value"], row["VALUE"]) == ("a", "a", "1", "1")
        assert dict(row) == {"k": "a", "value": "1"} and list(row.keys()) == ["k", "value"]
        assert tuple(row) == ("a", "1")
    with closing(opener()) as db:
        assert db.execute("SELECT k, v FROM meta").fetchall() == [("a", "1")]
        assert [r for r in db.execute("SELECT k FROM meta")] == [("a",)]


def test_upsert_and_conditional_claim_rowcount(opener):
    with closing(opener()) as db:
        upsert = store.upsert_sql("meta", ("k", "v"), ("k",))
        with db:
            db.execute(upsert, ("a", "1"))
            db.execute(upsert, ("a", "2"))
            db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT DO NOTHING", ("a", "3"))
        assert db.execute("SELECT v FROM meta").fetchall() == [("2",)]
        # report_operations.send_one: chỉ "giành" được lượt gửi khi trạng thái cũ là failed
        claim = ("INSERT INTO attempts VALUES (?, ?, 'unknown') ON CONFLICT(run_id, email) DO UPDATE SET state='unknown' "
                 "WHERE attempts.state IN ('failed')")
        with db:
            assert db.execute(claim, ("r", "x@example.test")).rowcount == 1
        with db:
            assert db.execute(claim, ("r", "x@example.test")).rowcount == 0
            db.execute("UPDATE attempts SET state='failed'")
        with db:
            assert db.execute(claim, ("r", "x@example.test")).rowcount == 1


def test_question_mark_and_percent_inside_literals(opener):
    with closing(opener()) as db:
        with db:
            db.executemany("INSERT INTO meta VALUES (?, ?)", [("https://www.youtube.com/watch?v=abc", "yt"),
                                                              ("100%", "pct"), ("it's", "quote")])
        sql = "SELECT v FROM meta WHERE (k LIKE 'https://www.youtube.com/watch?v=%' OR k = '100%' OR k = 'it''s') " \
              "AND v <> ? ORDER BY v"
        assert db.execute(sql, ("none",)).fetchall() == [("pct",), ("quote",), ("yt",)]


def test_error_classes_match_sqlite3(opener):
    with closing(opener()) as db:
        with db:
            db.execute("INSERT INTO meta VALUES (?, ?)", ("a", "1"))
        for bad in (("INSERT INTO meta VALUES (?, ?)", ("a", "2")),           # khóa chính
                    ("INSERT INTO child VALUES (?, ?)", ("c", "missing")),    # khóa ngoại
                    ("INSERT INTO nums (id) VALUES (?)", ("n",))):            # NOT NULL
            with pytest.raises(sqlite3.IntegrityError) as caught:
                with db:
                    db.execute(*bad)
            assert isinstance(caught.value, store.IntegrityError) and isinstance(caught.value, store.DatabaseError)
        with pytest.raises(store.OperationalError):
            db.execute("SELECT * FROM no_such_table")
        # lỗi ngoài giao dịch không làm hỏng kết nối (autocommit như sqlite3)
        assert db.execute("SELECT count(*) FROM meta").fetchone() == (1,)


def test_numbers_come_back_as_sqlite_types(opener):
    with closing(opener()) as db:
        with db:
            db.executemany("INSERT INTO nums VALUES (?, ?, ?)", [("a", 2, 0.5), ("b", 3, 1.25)])
        row = db.execute("SELECT sum(n), count(*), avg(n), sum(x), max(n) > 2, min(n) FROM nums").fetchone()
        assert row == (5, 2, 2.5, 1.75, 1, 2)
        assert [type(v) for v in row] == [int, int, float, float, int, int]
        assert json.dumps(row) == "[5, 2, 2.5, 1.75, 1, 2]"  # X17: Decimal không làm hỏng json.dumps


def test_readonly_connection_rejects_writes(opener):
    with closing(opener(readonly=True)) as db:
        assert db.execute("SELECT count(*) FROM meta").fetchone() == (0,)
        with pytest.raises(store.OperationalError):
            with db:
                db.execute("INSERT INTO meta VALUES (?, ?)", ("a", "1"))


def test_executemany_executescript_and_total_changes(opener):
    with closing(opener()) as db:
        with db:
            db.executemany("INSERT INTO meta VALUES (?, ?)", [(str(i), "v") for i in range(5)])
            db.execute("UPDATE meta SET v='w' WHERE k IN ('1', '2')")
        assert db.total_changes == 7
        db.executescript("INSERT INTO parent VALUES ('p'); INSERT INTO child VALUES ('c', 'p');")
        assert db.execute("SELECT count(*) FROM child").fetchone() == (1,)
        assert store.columns(db, "nums") == ["id", "n", "x"]


def test_text_order_matches_sqlite_byte_order(opener):
    words = ["b", "B", "a", "Z", "á", "Ở cữ", "ở cữ", "_x", "10", "9", "https://b.example", "https://A.example"]
    with closing(opener()) as db:
        with db:
            db.executemany("INSERT INTO meta VALUES (?, 'x')", [(w,) for w in words])
        got = [k for (k,) in db.execute("SELECT k FROM meta ORDER BY k")]
    assert got == sorted(words, key=lambda w: w.encode("utf-8"))  # X18: so theo byte UTF-8 như SQLite


def test_nul_characters_need_clean_text(opener):
    with closing(opener()) as db:
        with db:
            db.execute("INSERT INTO meta VALUES (?, ?)", ("clean", store.clean_text("a\x00b")))
        assert db.execute("SELECT v FROM meta WHERE k='clean'").fetchone() == ("ab",)
        if opener.backend == "postgres":  # X10: PostgreSQL từ chối NUL, SQLite thì nhận
            with pytest.raises(store.DatabaseError):
                with db:
                    db.execute("INSERT INTO meta VALUES (?, ?)", ("raw", "a\x00b"))


def test_lock_wait_gives_operational_error(opener):
    with closing(opener()) as db, db:
        db.execute("INSERT INTO meta VALUES (?, ?)", ("a", "1"))
    holder = opener()
    holder.execute("UPDATE meta SET v='2' WHERE k='a'")  # giữ khóa ghi
    try:
        with closing(opener(timeout=0.2)) as other:
            with pytest.raises(store.OperationalError):
                with other:
                    other.execute("UPDATE meta SET v='3' WHERE k='a'")
    finally:
        holder.rollback()
        holder.close()


def test_sqlite_transaction_statements(opener):
    # delivery.connect và subscriptions chạy "BEGIN IMMEDIATE" bên trong `with db:`; collect chạy "BEGIN" rồi commit()
    with closing(opener()) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO meta VALUES (?, ?)", ("a", "1"))
        db.execute("BEGIN")
        with pytest.raises(store.OperationalError):
            db.execute("BEGIN")
        db.execute("ROLLBACK")
        db.execute("BEGIN")
        db.execute("INSERT INTO meta VALUES (?, ?)", ("b", "2"))
        db.commit()
        assert not db.in_transaction
    with closing(opener()) as other:
        assert other.execute("SELECT k FROM meta ORDER BY k").fetchall() == [("a",), ("b",)]


def test_write_lock_serializes_writers(opener):
    # collect.save: "đọc last_hash rồi quyết định ghi" giữ khóa từ đầu giao dịch (X15)
    with closing(opener()) as first, closing(opener(timeout=0.3)) as second:
        store.write_lock(first, "collect.save")
        assert first.in_transaction
        with pytest.raises(store.OperationalError):
            store.write_lock(second, "collect.save", wait=0.3)
        first.commit()
        second.rollback()
        store.write_lock(second, "collect.save")
        second.execute("INSERT INTO meta VALUES (?, ?)", ("a", "1"))
        second.commit()
        assert first.execute("SELECT count(*) FROM meta").fetchone() == (1,)


def test_exists(tmp_path, monkeypatch):
    assert store.exists(":memory:") and not store.exists(tmp_path / "none.sqlite3")
    monkeypatch.setenv("MEDIREPORT_DB", "postgres")
    assert store.exists("delivery") and not store.exists(tmp_path / "none.sqlite3")


def test_backend_reads_dotenv_when_the_environment_is_silent(tmp_path, monkeypatch):
    """Giai đoạn G (08/12): MEDIREPORT_DB trong .env áp cho cả lệnh chạy tay; biến môi trường vẫn thắng."""
    (tmp_path / ".env").write_text("X=1\nMEDIREPORT_DB=postgres\nMEDIREPORT_DATABASE_URL=postgresql://u@h/db\n",
                                   encoding="utf-8")
    monkeypatch.setattr(store, "ROOT", tmp_path)
    monkeypatch.delenv("MEDIREPORT_DB", raising=False)
    monkeypatch.delenv("MEDIREPORT_DATABASE_URL", raising=False)
    assert store.backend() == "postgres"
    assert store.database_url() == "postgresql://u@h/db"
    monkeypatch.setenv("MEDIREPORT_DB", "sqlite")
    assert store.backend() == "sqlite"
    (tmp_path / ".env").write_text("X=1\n", encoding="utf-8")
    monkeypatch.delenv("MEDIREPORT_DB")
    assert store.backend() == "sqlite"
