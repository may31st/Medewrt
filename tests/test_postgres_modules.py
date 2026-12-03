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


@POSTGRES_ONLY
@pytest.mark.xfail(strict=True, reason="giai đoạn D: delivery_history kiểm path.exists(), PostgreSQL không có file "
                                       "(dùng store.exists)")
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
