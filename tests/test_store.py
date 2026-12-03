import sqlite3
from decimal import Decimal

import pytest

import store


def test_domain_names_map_to_current_files():
    assert store.path_of("collection").name == "collection.sqlite3"
    assert store.path_of("kite").parts[-2:] == ("chat", "index.sqlite3")
    assert store.path_of(":memory:") == ":memory:"


def test_connect_keeps_sqlite3_semantics(tmp_path):
    db = store.connect(tmp_path / "a.sqlite3", rows=True)
    with db:
        db.execute("CREATE TABLE t(k TEXT PRIMARY KEY, n INTEGER)")
        db.execute("INSERT INTO t VALUES ('a', 1)")
    row = db.execute("SELECT k, n FROM t").fetchone()  # `with db:` committed and left the connection open
    assert (row[0], row["n"]) == ("a", 1)
    with pytest.raises(store.OperationalError):
        db.execute("SELECT * FROM missing")
    assert issubclass(store.OperationalError, sqlite3.Error) and store.DatabaseError is sqlite3.Error


def test_readonly_refuses_writes(tmp_path):
    path = tmp_path / "ro.sqlite3"
    with sqlite3.connect(path) as w:
        w.execute("CREATE TABLE t(x)")
    ro = store.connect(path, readonly=True)
    with pytest.raises(store.OperationalError):
        ro.execute("INSERT INTO t VALUES (1)")


def test_create_dir_and_pragmas(tmp_path):
    db = store.connect(tmp_path / "deep" / "x.sqlite3", create_dir=True, wal=True, foreign_keys=True)
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert store.identity(db).endswith("x.sqlite3")


def test_backend_choice(monkeypatch, tmp_path):
    monkeypatch.setenv("MEDIREPORT_DB", "mysql")
    with pytest.raises(ValueError):
        store.connect(":memory:")
    # postgres chỉ áp cho file của một miền; DB tạm, ảnh chụp tuần và :memory: vẫn là SQLite (X2)
    monkeypatch.setenv("MEDIREPORT_DB", "postgres")
    assert isinstance(store.connect(":memory:"), sqlite3.Connection)
    assert isinstance(store.connect(tmp_path / "snapshot.sqlite3"), sqlite3.Connection)
    assert store.domain_of(store.DATABASES["delivery"]) == "delivery"
    assert store.domain_of(str(store.DATABASES["kite_history"])) == "kite_history"
    assert store.domain_of(tmp_path / "delivery.sqlite3") is None


def test_upsert_sql_matches_insert_or_replace():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")
    sql = store.upsert_sql("meta", ("k", "v"), ("k",))
    assert sql == "INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v"
    db.execute(sql, ("a", "1"))
    db.execute(sql, ("a", "2"))
    assert db.execute("SELECT * FROM meta").fetchall() == [("a", "2")]
    nothing = store.upsert_sql("p", ("id",), ("id",))
    assert nothing.endswith("ON CONFLICT(id) DO NOTHING")
    with pytest.raises(ValueError):
        store.upsert_sql("meta", ("v",), ("k",))


def test_translate_leaves_quoted_text_alone():
    sql = "SELECT url FROM items WHERE url LIKE 'https://www.youtube.com/watch?v=%' AND url NOT LIKE '%&lc=%' AND k=?"
    assert store.translate(sql) == ("SELECT url FROM items WHERE url LIKE 'https://www.youtube.com/watch?v=%%' "
                                    "AND url NOT LIKE '%%&lc=%%' AND k=%s")
    assert store.translate("SELECT 'it''s ?', \"a?b\" FROM t WHERE x=? AND y LIKE ? || '%'") == \
        "SELECT 'it''s ?', \"a?b\" FROM t WHERE x=%s AND y LIKE %s || '%%'"
    with pytest.raises(ValueError):
        store.translate("SELECT 'open")


def test_plain_and_clean_text():
    assert store.plain(Decimal("6334")) == 6334 and isinstance(store.plain(Decimal("6334")), int)
    assert store.plain(Decimal("1.5")) == 1.5
    assert store.plain("x") == "x"
    assert store.clean_text("a\x00b") == "ab" and store.clean_text(3) == 3


def test_stamp_follows_file_and_wal(tmp_path):
    path = tmp_path / "s.sqlite3"
    assert store.stamp(path) == (0, 0)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE t(x)")
    assert store.stamp(path)[0] > 0
