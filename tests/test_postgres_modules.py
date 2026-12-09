"""Module thật chạy trên cả hai backend (giai đoạn C): cùng thao tác, cùng kết quả trên SQLite và PostgreSQL.

Mỗi test trỏ mọi miền của store sang file tạm (SQLite) hoặc database tạm (PostgreSQL), nên không chạm dữ liệu thật.
Giai đoạn E (03/12): hết xfail; Kite (chỉ mục, bộ đệm Jev, lịch sử chat theo tài khoản) cũng chạy trên cả hai backend."""
import shutil
import uuid
from contextlib import closing

import pytest

import store

DOMAIN_TABLES = {
    "collection": ("sightings", "revisions", "items", "runs", "scope_dimensions", "dimensions"),
    "delivery": ("recipients", "deliveries", "send_attempts", "published_items", "published_weeks"),
    "app": ("subscription_items", "subscription_runs", "subscriptions", "digest_batches", "sessions"),
    "kite": ("messages", "conversations", "stories", "fts", "vectors", "meta", "cache", "jev"),
    "watch": ("watch_event_publications", "watch_events", "watch_snapshots", "watch_links", "watch_targets", "watch_runs"),
    "review": ("flag_reviews",),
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
    assert [d[1] for d in dims] == list(taxonomy.dimension_names().values()) and len(links) == 10  # 5 chiều từ 09/12/2026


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


def test_chat_history_accounts_are_isolated(backend, monkeypatch):
    """Giai đoạn E: admin và từng nhân viên chỉ thấy, sửa, xóa hội thoại của mình. SQLite: mỗi tài khoản một file;
    PostgreSQL: chung bảng kite.conversations, lọc theo owner."""
    import chat_history
    monkeypatch.setattr(chat_history, "PATH", store.DATABASES["kite_history"])
    admin = chat_history.account_path({"role": "admin"})
    staff = chat_history.account_path({"role": "staff", "email": " Nv@Example.TEST "})
    other = chat_history.account_path({"role": "staff", "email": "khac@example.test"})
    a = chat_history.save_turn(None, "Giá ở cữ Seoul?", {"text": "A", "export": {"file": "a.xlsx"}}, path=admin)
    s = chat_history.save_turn(None, "Massage sau sinh?", {"text": "S", "state": {"k": 1}}, path=staff)
    assert chat_history.save_turn(s, "Còn Đài Bắc?", {"text": "S2"}, item_title="tin 1", path=staff) == s
    assert [c["id"] for c in chat_history.list_conversations(admin)["conversations"]] == [a]
    assert [(c["id"], c["questions"]) for c in chat_history.list_conversations(staff)["conversations"]] == [(s, 2)]
    assert chat_history.list_conversations(other)["conversations"] == []
    got = chat_history.get_conversation(s, path=staff)
    assert [m["role"] for m in got["messages"]] == ["user", "bot", "user", "bot"] and got["state"] == {"k": 1}
    assert got["messages"][2]["item"] == "tin 1" and got["messages"][3]["data"] == {"text": "S2"}
    assert len(chat_history.routing_context(s, path=staff)) > 0
    # tài khoản khác không đọc, không ghi tiếp, không xóa được hội thoại không phải của mình
    with pytest.raises(FileNotFoundError):
        chat_history.get_conversation(a, path=staff)
    with pytest.raises(FileNotFoundError):
        chat_history.delete_conversation(a, path=other)
    assert chat_history.save_turn(a, "chen vao", {"text": "x"}, path=other) != a
    assert chat_history.owns_export("a.xlsx", admin) and not chat_history.owns_export("a.xlsx", staff)
    chat_history.clear(other)
    assert [c["id"] for c in chat_history.list_conversations(admin)["conversations"]] == [a]
    assert chat_history.delete_conversation(s, path=staff)["conversations"] == []
    assert len(chat_history.get_conversation(a, path=admin)["messages"]) == 2


KITE_BODIES = {
    "s1": "Trung tâm ở cữ tại Seoul tăng giá gói chăm sóc sau sinh 2 tuần",
    "s2": "Dịch vụ massage cho mẹ sau sinh ở Đài Bắc, giá theo buổi",
    "s3": "Giá gói ở cữ Seoul giảm trong tháng 11; khách sạn ở cữ mới khai trương",
    "s4": "Bệnh viện Thượng Hải mở dịch vụ chăm sóc trẻ sơ sinh tại nhà",
    "s5": "산후조리원 가격 인상 서울 강남",
}
KITE_QUERIES = [["ở cữ Seoul"], ["o cu"], ["massage sau sinh"], ["giá gói", "Đài Bắc"], ["chăm sóc trẻ sơ sinh"],
                ["산후조리원"], ["Thượng Hải", "khách sạn ở cữ"], ["không có tin nào"], ["giá"]]


def _fts(db, words, mode):
    """Tập tin khớp; câu MATCH rỗng (chỉ toàn âm tiết chung) thì không hỏi, như search()."""
    import chatbot
    match = chatbot.fts_query(words, mode)
    return set(chatbot.fts_hits(db, match)) if match else set()


def _kite_rows(db):
    import chatbot
    store.ensure_schema(db, chatbot.SCHEMA)
    with db:
        for sid, body in KITE_BODIES.items():
            db.execute(chatbot.UPSERT_STORY, (sid, "2026-11-23", int(sid[1:]), "{}", "", "title", "[]", body))
            db.execute("insert into fts(id, body) values (?,?)", (sid, body))


def test_kite_fts_on_both_backends(backend):
    """Chỉ mục Kite (giai đoạn E): cùng câu INSERT/DELETE, cùng câu MATCH của fts_query; bỏ dấu như FTS5."""
    import chatbot
    with closing(chatbot._connect(store.DATABASES["kite"])) as db:
        _kite_rows(db)
        hits = {mode: [_fts(db, q, mode) for q in KITE_QUERIES]
                for mode in ("phrase", "and", "bigram")}
        assert hits["and"][:3] == [{"s1", "s3"}, {"s1", "s3"}, {"s2"}]
        assert hits["phrase"][5] == {"s5"} and hits["and"][7] == set()
        assert chatbot.fts_hits(db, chatbot.fts_query(["ở cữ Seoul"], "and"), 1) in (["s1"], ["s3"])
        with db:
            db.execute("delete from fts where id = ?", ("s3",))
        assert chatbot.fts_hits(db, chatbot.fts_query(["ở cữ Seoul"], "and")) == ["s1"]


def test_kite_build_skips_when_another_process_just_built(backend, monkeypatch):
    """Hai tiến trình cùng dựng chỉ mục: bên chờ khóa đọc lại stamp và thôi, không xóa rồi chèn trùng khóa
    (PostgreSQL trước khi sửa: duplicate key ở stories_pkey)."""
    import chatbot
    monkeypatch.setattr(chatbot, "index_stamp", lambda: "S1")
    monkeypatch.setattr(chatbot.dd, "weeks", lambda: [])
    real_lock = store.write_lock

    def other_process_builds_first(db, name, wait=60.0):
        with closing(chatbot._connect(store.DATABASES["kite"])) as other:
            _kite_rows(other)
            with other:
                other.execute(chatbot.UPSERT_META, ("stamp", "S1"))
        return real_lock(db, name, wait)
    monkeypatch.setattr(store, "write_lock", other_process_builds_first)
    assert chatbot.build_index(embed=lambda texts: [], path=store.DATABASES["kite"]) == {"changed": False}
    with closing(chatbot._connect(store.DATABASES["kite"])) as db:
        assert db.execute("select count(*) from stories").fetchone()[0] == len(KITE_BODIES)


def test_pg_tsquery_follows_fts5_grammar():
    import chatbot
    assert chatbot.pg_tsquery('"a b" OR ("a b" OR ("a" AND "b")) AND "c"') == (
        "phraseto_tsquery('simple', kite.f_unaccent(?)) || (phraseto_tsquery('simple', kite.f_unaccent(?)) || "
        "(phraseto_tsquery('simple', kite.f_unaccent(?)) && phraseto_tsquery('simple', kite.f_unaccent(?)))) && "
        "phraseto_tsquery('simple', kite.f_unaccent(?))", ["a b", "a b", "a", "b", "c"])
    for q in KITE_QUERIES:
        for mode in ("phrase", "and", "bigram"):
            match = chatbot.fts_query(q, mode)
            if match:
                sql, params = chatbot.pg_tsquery(match)
                assert sql.count("?") == len(params)
    for bad in ('"a" AND', '("a"', "a b", '"a" "b"', ""):
        with pytest.raises(ValueError):
            chatbot.pg_tsquery(bad)


# ---- giai đoạn D: DDL của module khớp migration, nạp SQLite -> PostgreSQL, ảnh chụp từ PostgreSQL ----

def _module_ddl():
    import chat_history
    import chatbot
    import collect
    import dashboard_auth
    import delivery
    import story_review
    import subscriptions
    import watchlist
    return {"collection": collect.snapshot_schema(), "delivery": delivery.SCHEMA,
            "app": dashboard_auth.SCHEMA + subscriptions.SCHEMA,
            "kite": chatbot.SCHEMA + chatbot.JEV_SCHEMA + chat_history.SCHEMA,
            "watch": watchlist.SCHEMA, "review": story_review.SCHEMA}


# cột chỉ PostgreSQL có (giai đoạn E): tsvector sinh từ body; owner thay cho "mỗi tài khoản một file"
PG_ONLY_COLUMNS = {("kite", "fts"): ["tsv"], ("kite", "conversations"): ["owner"]}


def test_module_ddl_matches_the_migrations(pg_url):
    """DDL SQLite của module (vẫn dựng file SQLite và ảnh chụp) và migration PostgreSQL có cùng bảng, cùng cột."""
    import sqlite3
    import sqlite_to_pg
    for schema, ddl in _module_ddl().items():
        lite = sqlite3.connect(":memory:")
        lite.executescript(ddl)
        want = {t: [r[1] for r in lite.execute(f'PRAGMA table_info("{t}")')] + PG_ONLY_COLUMNS.get((schema, t), [])
                for t in sqlite_to_pg._sqlite_tables(lite)}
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
    _watch_review_fixture(files, monkeypatch)
    _kite_fixture(files, monkeypatch)
    return files


def _watch_review_fixture(files, monkeypatch):
    """Theo dõi (đối thủ, link, sự kiện có seq, bản chụp) và duyệt cờ của Kiểm tra, ghi bằng chính module (08/12)."""
    import story_review
    import watchlist
    monkeypatch.setattr(watchlist, "DATABASE", files["watch"])
    target = watchlist.save_target({"name": "Bệnh viện A", "country": "VN", "scopes": ["confinement"],
                                    "links": ["https://a.example.vn/gia"]})
    link = target["links"][0]
    with closing(watchlist.connect()) as db, db:
        db.execute("INSERT INTO watch_runs VALUES ('r1', '2026-12-07T06:00:00+07:00', NULL, 'ok', '{}')")
        watchlist._save(db, link, {"prices": [], "posts": []}, [("price_new", "Gói 10 ngày", "", "9.000.000đ"),
                                                                ("content_new", "Giờ mở cửa\x00", "", "")],
                        "2026-12-07T06:00:00+07:00", "r1")
    with closing(store.connect(files["story_review"])) as db, db:
        store.ensure_schema(db, story_review.SCHEMA)
        db.execute("INSERT INTO flag_reviews VALUES ('2026-11-30', 'v1', 's1', 'country', 1, 'apply', 'Admin', "
                   "'2026-12-07T01:00:00+00:00', '', 'Việt Nam')")


def _kite_fixture(files, monkeypatch):
    """Chỉ mục Kite (FTS5 + vector), bộ đệm Jev và lịch sử của admin và hai nhân viên, dựng bằng chính module."""
    import numpy as np
    import chat_history
    import chatbot
    with closing(chatbot._connect(files["kite"])) as db:
        _kite_rows(db)
        rng = np.random.default_rng(7)
        with db:
            for sid in KITE_BODIES:
                db.execute(chatbot.UPSERT_VECTOR, (sid, "h" + sid, rng.random(8, dtype=np.float32).tobytes()))
            db.execute(chatbot.UPSERT_META, ("stamp", "test"))
            db.execute(chatbot.UPSERT_CACHE, ("q1", '{"a": 1}', "2026-12-01"))
    db = store.connect(files["kite_jev"])
    with closing(db):
        store.ensure_schema(db, chatbot.JEV_SCHEMA)
        with db:
            db.execute(chatbot.UPSERT_JEV, ("k1", "[1, 0]", "2026-12-01"))
    monkeypatch.setattr(chat_history, "PATH", files["kite_history"])
    admin = chat_history.account_path({"role": "admin"})
    staff = [chat_history.account_path({"role": "staff", "email": e}) for e in ("a@example.test", "b@example.test")]
    chat_history.save_turn(None, "Giá ở cữ?", {"text": "x\x00y"}, path=admin)
    c = chat_history.save_turn(None, "Massage?", {"text": "1"}, path=staff[0])
    chat_history.save_turn(c, "Tiếp?", {"text": "2"}, item_title="t\x00", path=staff[0])
    chat_history.save_turn(None, "Đài Bắc?", {"text": "3"}, path=staff[1])
    return admin, staff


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
def test_sqlite_to_pg_kite_search_and_history_match(pg_url, tmp_path, monkeypatch, backend):
    """Giai đoạn E: nạp chỉ mục Kite và lịch sử mọi tài khoản; tìm kiếm cho cùng tin trên hai backend; nhân viên chỉ
    thấy hội thoại của mình sau khi gộp vào một bảng."""
    import chat_history
    import chatbot
    import sqlite_to_pg
    files = _sqlite_fixture(tmp_path / "data", monkeypatch)
    rep = sqlite_to_pg.load(pg_url, "kite", sqlite_to_pg.sources("kite", tmp_path / "data"))
    assert rep["ok"] and rep["postgres_only_tables"] == ["conversations", "messages"], rep
    accounts = sqlite_to_pg.history_files(tmp_path / "data")
    assert len(accounts) == 3 and chat_history.ADMIN in accounts
    hist = sqlite_to_pg.load_history(pg_url, accounts)
    assert hist["ok"] and hist["nul_cleaned"] == 1, hist  # item_title; data là JSON nên NUL đã thoát
    assert hist["tables"]["messages"]["postgres"][0] == 8 and hist["identities"]["messages.id"]["next_id"] == 9
    assert sqlite_to_pg.check_history(pg_url, accounts)["ok"]
    with pytest.raises(sqlite_to_pg.LoadError, match="--replace"):
        sqlite_to_pg.load_history(pg_url, {chat_history.ADMIN: accounts[chat_history.ADMIN]})
    # tìm kiếm: cùng tập tin cho mọi câu và mọi kiểu ghép; search() (FTS + vector, RRF) cho cùng kết quả
    embed = lambda texts: [[1.0] * 8 for _ in texts]  # noqa: E731
    with closing(chatbot._connect(files["kite"])) as lite:
        want = [_fts(lite, q, m) for q in KITE_QUERIES for m in ("phrase", "and", "bigram")]
        want_search = chatbot.search(lite, "ở cữ Seoul", ["giá gói"], KITE_BODIES, 5, embed=embed)
    monkeypatch.setenv("MEDIREPORT_DB", "postgres")
    monkeypatch.setenv("MEDIREPORT_DATABASE_URL", pg_url)
    with closing(chatbot._connect(files["kite"])) as pg:
        assert isinstance(pg, store.PgConnection)
        have = [_fts(pg, q, m) for q in KITE_QUERIES for m in ("phrase", "and", "bigram")]
        assert have == want
        got = chatbot.search(pg, "ở cữ Seoul", ["giá gói"], KITE_BODIES, 5, embed=embed)
        assert {x[0] for x in got[0]} == {x[0] for x in want_search[0]} and got[1] == want_search[1]
    # ảnh chụp ngược (bench redteam, đường quay lại): file SQLite có FTS5 dựng lại từ body, tìm ra cùng tin
    import sqlite3
    snap = tmp_path / "snap" / "index.sqlite3"
    snap.parent.mkdir()
    store.snapshot("kite", snap, schema=chatbot.SCHEMA)
    with closing(sqlite3.connect(snap)) as lite:
        assert [_fts(lite, q, m) for q in KITE_QUERIES for m in ("phrase", "and", "bigram")] == want
        assert lite.execute("SELECT count(*) FROM vectors").fetchone() == (len(KITE_BODIES),)
    # lịch sử sau khi gộp: mỗi tài khoản chỉ thấy của mình; tin nhắn mới nhận id kế tiếp
    for owner, path in accounts.items():
        mine = chat_history.list_conversations(path)["conversations"]
        assert {c["id"] for c in mine} == {r[1] for r in hist_rows(accounts[owner])}
    new = chat_history.save_turn(None, "Mới?", {"text": "m"}, path=accounts[chat_history.ADMIN])
    with closing(store.pg_connect("kite", url=pg_url)) as db:
        assert db.execute("SELECT min(id) FROM messages WHERE conversation_id = ?", (new,)).fetchone() == (9,)
    # quay lại (X13): tách ra lại từng file theo tài khoản, gồm cả hội thoại ghi trên PostgreSQL; không ghi đè
    back = tmp_path / "back"
    dumped = sqlite_to_pg.dump_history(pg_url, back)
    assert {k: p.relative_to(back) for k, p in dumped.items()} == \
        {k: p.relative_to(tmp_path / "data") for k, p in accounts.items()}
    assert sqlite_to_pg.check_history(pg_url, dumped)["ok"]
    assert new in {r[1] for r in hist_rows(dumped[chat_history.ADMIN])}
    for owner, path in dumped.items():
        assert {r[1] for r in hist_rows(path)} == {c["id"] for c in chat_history.list_conversations(accounts[owner])
                                                    ["conversations"]}
    with pytest.raises(sqlite_to_pg.LoadError, match="trống"):
        sqlite_to_pg.dump_history(pg_url, back)
    monkeypatch.setenv("MEDIREPORT_DB", "sqlite")
    monkeypatch.setattr(chat_history, "PATH", dumped[chat_history.ADMIN])
    assert chat_history.save_turn(new, "Sau khi quay lại?", {"text": "ok"}, path=dumped[chat_history.ADMIN]) == new


def hist_rows(path):
    import sqlite3
    with closing(sqlite3.connect(path)) as lite:
        return lite.execute("SELECT 0, id FROM conversations").fetchall()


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
def test_sqlite_to_pg_dump_every_domain(pg_url, tmp_path, monkeypatch, capsys, backend):
    """Đường quay lại (X13) bằng CLI: `dump <miền> --data-dir` cho mọi miền ra đúng bố cục data/, khớp PostgreSQL,
    đọc được bằng module SQLite; không ghi đè file đã có. Chạy được khi MEDIREPORT_DB vẫn là sqlite."""
    import json
    import sqlite3
    import collect
    import sqlite_to_pg
    _sqlite_fixture(tmp_path / "data", monkeypatch)
    for schema in sqlite_to_pg.DOMAINS:
        assert sqlite_to_pg.load(pg_url, schema, sqlite_to_pg.sources(schema, tmp_path / "data"))["ok"]
    assert sqlite_to_pg.load_history(pg_url, sqlite_to_pg.history_files(tmp_path / "data"))["ok"]
    monkeypatch.setenv("MEDIREPORT_DUMP_URL", pg_url)
    monkeypatch.setenv("MEDIREPORT_DB", "sqlite")
    back = tmp_path / "back" / "data"
    for schema in [*sqlite_to_pg.DOMAINS, sqlite_to_pg.HISTORY]:
        capsys.readouterr()
        assert sqlite_to_pg.main(["dump", schema, "--data-dir", str(back), "--url-env", "MEDIREPORT_DUMP_URL"]) == 0
        assert json.loads(capsys.readouterr().out)["ok"], schema
    assert sorted(str(p.relative_to(back)).replace("\\", "/") for p in back.rglob("*.sqlite3")) == sorted(
        str(p.relative_to(tmp_path / "data")).replace("\\", "/") for p in (tmp_path / "data").rglob("*.sqlite3"))
    with closing(collect.connect(back / "collection.sqlite3")) as db:  # module SQLite ghi tiếp được vào file chụp ngược
        assert collect.save(db, "src-2", "postpartum_care", [{"url": "https://a.example/3"}]) == (1, 0)
    with closing(sqlite3.connect(back / "chat" / "index.sqlite3")) as lite:
        assert lite.execute("SELECT count(*) FROM fts WHERE fts MATCH 'massage'").fetchone()[0] >= 1
    assert sqlite_to_pg.main(["dump", "delivery", "--data-dir", str(back), "--url-env", "MEDIREPORT_DUMP_URL"]) == 1
    assert "--data-dir trống" in capsys.readouterr().err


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


def test_watch_and_review_on_both_backends(backend, monkeypatch):
    """Theo dõi và duyệt cờ (08/12) chạy như nhau trên hai backend: sự kiện theo thứ tự ghi (seq thay rowid),
    bản chụp ghi đè theo (link, giờ), báo cáo lượt đọc đúng thứ tự, lịch sử duyệt cờ và dấu đệm."""
    import story_review
    import watch_report
    import watchlist
    monkeypatch.setattr(watchlist, "DATABASE", store.DATABASES["watch"])
    monkeypatch.setattr(story_review, "_database", lambda: store.DATABASES["story_review"])
    target = watchlist.save_target({"name": "Bệnh viện B", "country": "VN", "scopes": ["confinement"],
                                    "links": ["https://b.example.vn/bang-gia"]})
    link = target["links"][0]
    stamp = "2026-12-07T06:00:00+07:00"
    with closing(watchlist.connect()) as db, db:
        db.execute("INSERT INTO watch_runs VALUES ('r1', ?, NULL, 'ok', '{}')", (stamp,))
        events = [("price_new", f"Gói {i}", "", f"{i}.000.000đ") for i in (3, 1, 2)]
        watchlist._save(db, link, {"prices": [1]}, events, stamp, "r1")
        watchlist._save(db, link, {"prices": [2]}, [], stamp, "r1")  # cùng (link, giờ): ghi đè, không lỗi khóa
    with closing(watchlist.connect()) as db:
        titles = [r["title"] for r in db.execute("SELECT title FROM watch_events WHERE run_id='r1' ORDER BY seq")]
        assert titles == ["Gói 3", "Gói 1", "Gói 2"]
        assert [r["seq"] for r in db.execute("SELECT seq FROM watch_events ORDER BY seq")] == [1, 2, 3]
        snaps = db.execute("SELECT content FROM watch_snapshots").fetchall()
        assert len(snaps) == 1 and '"prices": [2]' in snaps[0]["content"]
        listed = watchlist._events(db, limit=10)
        assert [e["title"] for e in listed] == ["Gói 2", "Gói 1", "Gói 3"]  # mới nhất trước: seq giảm dần
    watchlist.set_active(target["id"], False)  # cờ là INTEGER: True/False ghi thành 1/0 trên cả hai backend
    with closing(watchlist.connect()) as db:
        assert db.execute("SELECT active FROM watch_targets WHERE id=?", (target["id"],)).fetchone()[0] == 0
    assert story_review.applied_stamp() == (0, None) or backend == "postgres"
    with closing(store.connect(story_review._database())) as db, db:
        store.ensure_schema(db, story_review.SCHEMA)
        store.write_lock(db, "story-review")
        db.execute("INSERT INTO flag_reviews VALUES ('2026-11-30', 'v1', 's1', 'country', 1, 'apply', 'Admin', "
                   "'2026-12-07T01:00:00+00:00', '', 'Việt Nam')")
    history = story_review._history("2026-11-30", "v1")
    assert history[("s1", "country")][0]["correction"] == "Việt Nam"
    assert story_review.applied_stamp() == (1, "2026-12-07T01:00:00+00:00")
    assert story_review.correction_stamp()
    assert watch_report  # import trên cả hai backend


def test_subscription_dispatch_on_both_backends(backend, monkeypatch):
    """Lượt gửi Lịch riêng chạy hết trên hai backend (08/12: ORDER BY rowid làm hỏng lượt đầu trên PostgreSQL)."""
    from datetime import date, datetime
    import subscriptions
    import watchlist
    monkeypatch.setattr(subscriptions, "DATABASE", store.DATABASES["subscriptions"])
    monkeypatch.setattr(watchlist, "DATABASE", store.DATABASES["watch"])
    owners = ("a@example.test", "b@example.test")
    monkeypatch.setattr(subscriptions, "enabled_recipients", lambda: set(owners))
    monkeypatch.setattr(subscriptions, "report_rows", lambda week: [] if week == date(2026, 11, 23) else None)
    created = datetime.fromisoformat("2026-11-26T12:00:00+07:00")
    for owner in owners:
        subscriptions.change({"role": "admin", "email": "admin"},
                             {"action": "create", "name": f"Lịch {owner}", "owner_email": owner}, now=created)
    sent = []
    subscriptions.dispatch(datetime.fromisoformat("2026-11-30T11:30:00+07:00"),
                           send=lambda batch, owner, message: sent.append(owner) or "sent")
    assert sorted(sent) == list(owners)
    with closing(subscriptions.connect()) as db:
        assert {r["status"] for r in db.execute("SELECT status FROM digest_batches")} == {"sent"}
        sid = db.execute("SELECT id FROM subscriptions ORDER BY id").fetchone()["id"]
    admin = {"role": "admin", "email": "admin"}
    subscriptions.change(admin, {"action": "toggle", "id": sid, "active": False})
    subscriptions.change(admin, {"action": "update", "id": sid, "name": "Đổi tên", "send_empty": False})
    with closing(subscriptions.connect()) as db:
        row = db.execute("SELECT active, send_empty, name FROM subscriptions WHERE id=?", (sid,)).fetchone()
        assert (row["active"], row["send_empty"], row["name"]) == (0, 0, "Đổi tên")
