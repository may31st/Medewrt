"""Module thật chạy trên cả hai backend (giai đoạn C): cùng thao tác, cùng kết quả trên SQLite và PostgreSQL.

Mỗi test trỏ mọi miền của store sang file tạm (SQLite) hoặc database tạm (PostgreSQL), nên không chạm dữ liệu thật.
Các module chưa chạy được trên PostgreSQL được đánh dấu xfail(strict): khi giai đoạn D sửa xong, test sẽ báo để bỏ dấu."""
import shutil
import uuid
from contextlib import closing

import pytest

import store

DOMAIN_TABLES = {
    "collection": ("sightings", "revisions", "items", "runs", "scope_dimensions", "dimensions"),
    "delivery": ("recipients", "deliveries", "send_attempts", "published_items", "published_weeks"),
    "app": ("subscription_items", "subscription_runs", "subscriptions", "digest_batches", "sessions"),
    "kite": ("messages", "conversations", "stories", "vectors", "meta", "cache", "jev"),
}


@pytest.fixture(params=["sqlite", "postgres"])
def backend(request, tmp_path, monkeypatch):
    """Đặt backend và trỏ mọi miền sang chỗ tạm. Trả về tên backend."""
    files = {name: tmp_path / f"{name}.sqlite3" for name in store.DATABASES}
    for name, path in files.items():
        monkeypatch.setitem(store.DATABASES, name, path)
    monkeypatch.setenv("MEDIREPORT_DB", request.param)
    if request.param == "postgres":
        url = request.getfixturevalue("pg_url")
        monkeypatch.setenv("MEDIREPORT_DATABASE_URL", url)
        for schema, tables in DOMAIN_TABLES.items():
            with closing(store.pg_connect(schema, url=url)) as db:
                db.executescript(f"TRUNCATE {', '.join(tables)} CASCADE")
    return request.param


def test_migrations_are_applied_once(pg_url, tmp_path):
    import migrate
    result = migrate.status(pg_url)
    assert result["pending"] == [] and result["changed"] == []
    assert result["applied"] == [name for _, name, _, _ in migrate.files()]
    assert migrate.apply(pg_url) == []
    edited = tmp_path / "migrations"
    shutil.copytree(migrate.MIGRATIONS, edited)
    target = sorted(edited.glob("*.sql"))[-1]
    target.write_text(target.read_text(encoding="utf-8") + "\n-- sửa sau khi đã chạy\n", encoding="utf-8")
    with pytest.raises(migrate.MigrationError, match="bị sửa"):
        migrate.apply(pg_url, folder=edited)
    (edited / "7_bad.sql").write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(migrate.MigrationError, match="sai mẫu"):
        migrate.files(edited)


def test_migrations_refuse_a_database_with_another_collation(pg_url):
    import psycopg
    from psycopg.conninfo import make_conninfo
    import migrate
    admin_url = store.database_url("MEDIREPORT_TEST_DATABASE_URL")
    name = f"medireport_libc_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        try:
            admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0 LOCALE_PROVIDER libc LOCALE \'en_US.utf8\'')
        except psycopg.Error:
            pytest.skip("máy chủ test không có locale en_US.utf8")
    try:
        with pytest.raises(migrate.MigrationError, match="C.UTF-8"):
            migrate.apply(make_conninfo(admin_url, dbname=name))
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_collect_connect_creates_the_same_taxonomy(backend):
    import collect
    import taxonomy
    with closing(collect.connect(store.DATABASES["collection"])) as db:
        assert isinstance(db, store.PgConnection) == (backend == "postgres")
        scopes = db.execute("SELECT id, name, countries, reported, position FROM scopes ORDER BY position").fetchall()
        dims = db.execute("SELECT id, name, position FROM dimensions ORDER BY position").fetchall()
        links = db.execute("SELECT scope_id, dimension_id FROM scope_dimensions ORDER BY 1, 2").fetchall()
        assert taxonomy.sync(db) is False  # mở lại không ghi
    assert [s[0] for s in scopes] == list(taxonomy.scope_codes())
    assert [d[1] for d in dims] == list(taxonomy.dimension_names().values()) and len(links) == 8


def test_collect_save_counts_and_rows(backend):
    import collect
    rows = [{"url": "https://a.example/1", "title": "Ở cữ", "n": 1}, {"url": "https://a.example/2", "title": "b"}]
    with closing(collect.connect(store.DATABASES["collection"])) as db:
        assert collect.save(db, "src-1", "confinement", rows) == (2, 0)
        assert collect.save(db, "src-1", "confinement", rows) == (0, 0)
        assert collect.save(db, "src-2", "postpartum_care", [dict(rows[0], n=2)]) == (0, 1)
        items = db.execute("SELECT url, last_hash FROM items ORDER BY url").fetchall()
        revisions = db.execute("SELECT id, url, payload FROM revisions ORDER BY id").fetchall()
        sightings = db.execute("SELECT source_id, scope, url FROM sightings ORDER BY 1, 2, 3").fetchall()
        newest = db.execute("SELECT r.url, r.payload FROM revisions r JOIN (SELECT url, max(id) AS id FROM revisions "
                            "GROUP BY url) m ON m.id = r.id ORDER BY r.url").fetchall()
    assert [r[0] for r in revisions] == [1, 2, 3]  # id tự tăng bắt đầu từ 1 như SQLite
    assert len(items) == 2 and len(sightings) == 3 and '"n": 2' in newest[0][1]
    with pytest.raises(store.IntegrityError):  # PostgreSQL: khóa ngoại tới scopes; SQLite: không có, nên giả lập
        with closing(collect.connect(store.DATABASES["collection"])) as db:
            if backend == "sqlite":
                raise store.IntegrityError("sqlite has no sightings.scope foreign key")
            collect.save(db, "src-3", "no_such_scope", rows[:1])


def test_delivery_recipients(backend):
    import delivery
    path = store.DATABASES["delivery"]
    assert delivery.recipient_settings(path, email="b@gmail.com", add=True) == [{"email": "b@gmail.com", "enabled": True}]
    with pytest.raises(ValueError):
        delivery.recipient_settings(path, email="b@gmail.com", add=True)
    result = delivery.import_recipients(["A@gmail.com", "b@gmail.com", "not-an-email"], path)
    assert (result["added"], result["duplicates"], result["invalid"]) == (1, 1, 1)
    delivery.recipient_settings(path, email="a@gmail.com", enabled=False)
    assert delivery.recipient_settings(path) == [{"email": "a@gmail.com", "enabled": False},
                                                 {"email": "b@gmail.com", "enabled": True}]
    delivery.recipient_settings(path, email="a@gmail.com", remove=True)
    assert [r["email"] for r in delivery.recipient_settings(path)] == ["b@gmail.com"]


POSTGRES_ONLY = pytest.mark.parametrize("backend", ["postgres"], indirect=True)


def test_delivery_history_reads_the_domain(backend):
    import delivery
    path = store.DATABASES["delivery"]
    with closing(delivery.connect(path)) as db, db:
        db.execute("INSERT INTO deliveries VALUES (?, ?)", ("<weekly-2026-11-23.abc@gmail.com>", "2026-11-30T02:31:00"))
    assert delivery.delivery_history(path, run_id="weekly-2026-11-23") == ["2026-11-30T02:31:00"]


def test_dashboard_sessions(backend):
    import dashboard_auth
    path = store.DATABASES["auth"]
    user = {"role": "staff", "email": "staff@example.test", "name": "Staff"}
    token = dashboard_auth.create_session(user, path)
    found = dashboard_auth.current_user(token, path, recipients=[{"email": "staff@example.test", "enabled": True}])
    assert found and found["email"] == "staff@example.test"
    dashboard_auth.end_session(token, path)
    assert not dashboard_auth.current_user(token, path, recipients=[{"email": "staff@example.test", "enabled": True}])


@POSTGRES_ONLY
@pytest.mark.xfail(strict=True, reason="giai đoạn D: chat_history chạy DDL SQLite (AUTOINCREMENT) mỗi lần mở; "
                                       "lịch sử nhân viên là file riêng từng tài khoản (history-staff/*.sqlite3)")
def test_chat_history_on_postgres(backend):
    import chat_history
    path = store.DATABASES["kite_history"]
    chat_history.save_turn("a" * 32, "Câu hỏi?", {"text": "Trả lời"}, path=path)
    assert [c["id"] for c in chat_history.list_conversations(path)] == ["a" * 32]


@POSTGRES_ONLY
@pytest.mark.xfail(strict=True, reason="giai đoạn E: chỉ mục Kite dùng FTS5 và vector blob; PostgreSQL dùng tsvector "
                                       "và pgvector, đo bằng bench_chat.py")
def test_kite_index_on_postgres(backend):
    import chatbot
    with closing(chatbot._connect(store.DATABASES["kite"])) as db:
        assert db.execute("SELECT count(*) FROM fts").fetchone() == (0,)


# ---- giai đoạn D: DDL của module khớp migration, nạp SQLite -> PostgreSQL, ảnh chụp từ PostgreSQL ----

def _module_ddl():
    import collect
    import dashboard_auth
    import delivery
    import subscriptions
    return {"collection": collect.snapshot_schema(), "delivery": delivery.SCHEMA,
            "app": dashboard_auth.SCHEMA + subscriptions.SCHEMA}


def test_module_ddl_matches_the_migrations(pg_url):
    """DDL SQLite của module (vẫn dựng file SQLite và ảnh chụp) và migration PostgreSQL có cùng bảng, cùng cột."""
    import sqlite3
    for schema, ddl in _module_ddl().items():
        lite = sqlite3.connect(":memory:")
        lite.executescript(ddl)
        want = {t: [r[1] for r in lite.execute(f'PRAGMA table_info("{t}")')]
                for (t,) in lite.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        with closing(store.pg_connect(schema, url=pg_url)) as db:
            have = {t: [r[0] for r in db.execute("SELECT column_name FROM information_schema.columns WHERE "
                                                 "table_schema=? AND table_name=? ORDER BY ordinal_position", (schema, t))]
                    for t in want}
            tables = {t for (t,) in db.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=?",
                                               (schema,))}
        assert have == want and tables == set(want), schema


def _sqlite_fixture(folder, monkeypatch):
    """Dựng các file SQLite của ba miền bằng chính module (backend sqlite) với dữ liệu mẫu, kể cả NUL và id rời."""
    import collect
    import dashboard_auth
    import delivery
    import subscriptions
    monkeypatch.setenv("MEDIREPORT_DB", "sqlite")
    files = {name: folder / rel for name, rel in store.FILES.items()}
    (folder / "chat").mkdir(parents=True)
    for name, path in files.items():
        monkeypatch.setitem(store.DATABASES, name, path)
    monkeypatch.setattr(subscriptions, "DATABASE", files["subscriptions"])
    with closing(collect.connect(files["collection"])) as db:
        collect.save(db, "src-1", "confinement", [{"url": "https://a.example/1", "title": "Ở cữ\x00"},
                                                  {"url": "https://a.example/2", "title": "b"}])
        collect.save(db, "src-1", "confinement", [{"url": "https://a.example/1", "title": "đổi"}])
        with db:
            db.execute("DELETE FROM revisions WHERE id=1")  # id rời: max(id)=3 nhưng chỉ còn 2 dòng
            db.execute("INSERT INTO runs(source_id,observed_at,status,found,added,changed,detail,duration_ms) "
                       "VALUES ('src-1','2026-12-01T00:00:00+00:00','ok',2,2,0,?,1200)", ("a\x00b",))
    delivery.recipient_settings(files["delivery"], email="b@gmail.com", add=True)
    with closing(delivery.connect(files["delivery"])) as db, db:
        db.execute("INSERT INTO deliveries VALUES (?, ?)", ("<weekly-2026-11-23.x@gmail.com>", "2026-11-30T02:31:00"))
        db.execute("INSERT INTO published_weeks VALUES ('i1', '2026-11-23')")
    dashboard_auth.create_session({"role": "staff", "email": "s@example.test", "name": "S"}, files["auth"])
    with closing(subscriptions.connect()) as db, db:
        db.execute("INSERT INTO digest_batches VALUES ('b1', 's@example.test', 'sent', '2026-12-01')")
    return files


@POSTGRES_ONLY
def test_sqlite_to_pg_loads_checks_and_continues_ids(pg_url, tmp_path, monkeypatch, backend):
    import collect
    import sqlite_to_pg
    _sqlite_fixture(tmp_path / "data", monkeypatch)
    reports = {}
    for schema in sqlite_to_pg.DOMAINS:
        files = sqlite_to_pg.sources(schema, tmp_path / "data")
        reports[schema] = sqlite_to_pg.load(pg_url, schema, files)
        assert reports[schema]["ok"], reports[schema]
        assert sqlite_to_pg.check(pg_url, schema, files)["ok"]
    assert reports["collection"]["nul_cleaned"] == 1  # runs.detail; payload là JSON nên NUL đã thành \u0000
    assert reports["collection"]["tables"]["revisions"]["sqlite"][0] == 2
    assert reports["collection"]["identities"]["revisions.id"] == {"max_id": 3, "next_id": 4, "ok": True}
    assert reports["app"]["tables"]["sessions"]["postgres"][0] == 1
    # nạp lại cùng dữ liệu: cho cùng kết quả; đích có dòng mà nguồn không có (đã ghi trên PostgreSQL): dừng
    assert sqlite_to_pg.load(pg_url, "delivery", sqlite_to_pg.sources("delivery", tmp_path / "data"))["ok"]
    with closing(store.pg_connect("delivery", url=pg_url)) as db, db:
        db.execute("INSERT INTO recipients VALUES ('new@gmail.com', 1)")
    with pytest.raises(sqlite_to_pg.LoadError, match="--replace"):
        sqlite_to_pg.load(pg_url, "delivery", sqlite_to_pg.sources("delivery", tmp_path / "data"))
    assert sqlite_to_pg.load(pg_url, "delivery", sqlite_to_pg.sources("delivery", tmp_path / "data"),
                             replace=True)["ok"]
    # ghi sau khi nạp (X14): revision mới nhận id 4, không trùng khóa
    monkeypatch.setenv("MEDIREPORT_DB", "postgres")
    with closing(collect.connect("collection")) as db:
        assert collect.save(db, "src-2", "postpartum_care", [{"url": "https://a.example/3"}]) == (1, 0)
        assert db.execute("SELECT max(id) FROM revisions").fetchone() == (4,)
        with db:
            run = db.execute("INSERT INTO runs(source_id, observed_at, status) VALUES ('x', 'y', 'ok') RETURNING id")
            assert run.fetchone()[0] == 2


@POSTGRES_ONLY
def test_snapshot_from_postgres_matches(pg_url, tmp_path, monkeypatch, backend):
    """Ảnh chụp tuần lấy từ PostgreSQL là file SQLite cùng dạng, cùng dữ liệu (X2, đường quay lại X13)."""
    import collect
    import sqlite_to_pg
    _sqlite_fixture(tmp_path / "data", monkeypatch)
    sqlite_to_pg.load(pg_url, "collection", sqlite_to_pg.sources("collection", tmp_path / "data"))
    monkeypatch.setenv("MEDIREPORT_DB", "postgres")
    out = tmp_path / "snap" / "data" / "collection.sqlite3"
    out.parent.mkdir(parents=True)
    with pytest.raises(ValueError):
        store.snapshot("collection", out)  # thiếu DDL
    store.snapshot("collection", out, schema=collect.snapshot_schema())
    report = sqlite_to_pg.check(pg_url, "collection", sqlite_to_pg.sources("collection", tmp_path / "snap" / "data"))
    assert report["ok"] and report["postgres_only_tables"] == [], report
    import sqlite3
    with closing(sqlite3.connect(out)) as lite:  # đọc được như file cũ: chỉ mục, cột duration_ms
        assert lite.execute("SELECT name FROM sqlite_master WHERE name='revisions_url_id'").fetchone()
        assert store.columns(lite, "runs")[-1] == "duration_ms"


@POSTGRES_ONLY
def test_sqlite_to_pg_failure_loads_nothing(pg_url, tmp_path, monkeypatch, backend):
    """Một dòng hỏng (scope không có trong danh mục) làm hủy cả miền: dữ liệu đã có trên PostgreSQL giữ nguyên."""
    import psycopg
    import sqlite3
    import sqlite_to_pg
    files = _sqlite_fixture(tmp_path / "data", monkeypatch)
    assert sqlite_to_pg.load(pg_url, "collection", sqlite_to_pg.sources("collection", tmp_path / "data"))["ok"]
    with closing(sqlite3.connect(files["collection"])) as lite, lite:
        lite.execute("INSERT INTO items VALUES ('https://a.example/9', 'h', 'now')")
        lite.execute("INSERT INTO sightings VALUES ('src-9', 'no_such_scope', 'https://a.example/9', 'now')")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        sqlite_to_pg.load(pg_url, "collection", sqlite_to_pg.sources("collection", tmp_path / "data"), replace=True)
    with closing(store.pg_connect("collection", url=pg_url)) as db:
        assert db.execute("SELECT count(*) FROM items").fetchone() == (2,)  # bản nạp trước, không phải 0 hay 3
        assert db.execute("SELECT count(*) FROM sightings").fetchone() == (2,)
    monkeypatch.setenv("PG_TEST_URL", pg_url)
    assert sqlite_to_pg.main(["load", "collection", "--replace", "--data-dir", str(tmp_path / "data"),
                              "--url-env", "PG_TEST_URL"]) == 1  # CLI: một dòng STOP, không traceback
