"""Nạp dữ liệu SQLite vào PostgreSQL theo từng miền (giai đoạn D) và kiểm hai bên khớp nhau.

    python -X utf8 -B src/sqlite_to_pg.py load app            # auth.sqlite3 + subscriptions.sqlite3 -> schema app
    python -X utf8 -B src/sqlite_to_pg.py load delivery
    python -X utf8 -B src/sqlite_to_pg.py load collection --replace
    python -X utf8 -B src/sqlite_to_pg.py check collection     # chỉ so, không ghi

Chuỗi kết nối: MEDIREPORT_DATABASE_URL (.env) hoặc --url-env; không in ra. File nguồn: data/ (hoặc --data-dir, ví dụ
một bản sao). Database đích phải đã chạy `src/migrate.py apply`.

Mỗi miền nạp trong một giao dịch: hoặc đủ cả miền, hoặc không gì cả. Cổng của giai đoạn D:
- mỗi bảng có số dòng và checksum (SHA-256 của các dòng đã chuẩn hóa, sắp theo thứ tự) hai bên bằng nhau;
- bộ đếm id tự tăng (identity) đã đặt sau max(id), nên lần ghi đầu tiên sau khi nạp không trùng khóa (X14).
Ký tự NUL trong chuỗi bị bỏ khi nạp (X10), được đếm trong báo cáo và tính vào checksum phía SQLite.
Bảng đích phải trống, hoặc chỉ chứa dòng mà nguồn cũng có (danh mục scopes do migration nạp; nạp lại cùng dữ liệu).
Đích có dòng mà nguồn không có (đã ghi trên PostgreSQL sau lần nạp trước) thì dừng, không mất dữ liệu.
`--replace` xóa mọi bảng sẽ nạp của miền trước khi nạp (nạp lại khi chạy bóng, X12)."""
import argparse
import hashlib
import json
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

import store

# Miền PostgreSQL -> các miền của store (mỗi miền một file SQLite hiện tại). Kite: giai đoạn E.
DOMAINS = {"app": ("auth", "subscriptions"), "delivery": ("delivery",), "collection": ("collection",)}
SKIP = ("sqlite_",)  # bảng nội bộ của SQLite (sqlite_sequence, sqlite_stat1)


class LoadError(RuntimeError):
    pass


def sources(schema, data_dir=None):
    """{tên miền store: đường dẫn file SQLite} của một miền PostgreSQL. `data_dir` thay thư mục data/ (bản sao)."""
    if schema not in DOMAINS:
        raise LoadError(f"miền {schema}: chỉ nhận {', '.join(DOMAINS)}")
    out = {}
    for name in DOMAINS[schema]:
        out[name] = Path(data_dir) / store.FILES[name] if data_dir else store.DATABASES[name]
    return out


def _canonical(value):
    if value is None:
        return "\\N"
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "x" + bytes(value).hex()
    if isinstance(value, str):
        return "s" + store.clean_text(value)
    return str(value)


def checksum(rows):
    """SHA-256 của các dòng đã chuẩn hóa, sắp trong Python (không phụ thuộc thứ tự sắp của từng backend)."""
    lines = sorted("\x1f".join(_canonical(v) for v in row) for row in rows)
    digest = hashlib.sha256()
    for line in lines:
        digest.update(line.encode("utf-8", "surrogatepass") + b"\x1e")
    return len(lines), digest.hexdigest()


def _sqlite_tables(db):
    return [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
            if not t.startswith(SKIP)]


def _sqlite_columns(db, table):
    return [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]


def _pg_tables(pg, schema):
    """{bảng: [cột]} của schema đích."""
    out = {}
    for table, column in pg.execute("SELECT table_name, column_name FROM information_schema.columns "
                                    "WHERE table_schema = %s ORDER BY table_name, ordinal_position", (schema,)):
        out.setdefault(table, []).append(column)
    return out


def _fk_order(pg, schema, tables):
    """Thứ tự nạp: bảng được tham chiếu trước bảng tham chiếu nó (khóa ngoại trong cùng schema)."""
    edges = {t: set() for t in tables}
    for child, parent in pg.execute(
            "SELECT c.conrelid::regclass::text, c.confrelid::regclass::text FROM pg_constraint c "
            "JOIN pg_namespace n ON n.oid = c.connamespace WHERE c.contype = 'f' AND n.nspname = %s", (schema,)):
        child, parent = child.split(".")[-1].strip('"'), parent.split(".")[-1].strip('"')
        if child in edges and parent in edges and child != parent:
            edges[child].add(parent)
    order, done = [], set()

    def visit(table, path=()):
        if table in done:
            return
        if table in path:
            raise LoadError(f"khóa ngoại vòng tròn: {' -> '.join(path + (table,))}")
        for parent in sorted(edges[table]):
            visit(parent, path + (table,))
        done.add(table)
        order.append(table)
    for table in sorted(tables):
        visit(table)
    return order


def _identities(pg, schema):
    return [(t, c) for t, c in pg.execute("SELECT table_name, column_name FROM information_schema.columns "
                                          "WHERE table_schema = %s AND is_identity = 'YES' ORDER BY 1", (schema,))]


def _plan(pg, schema, files):
    """[(bảng, cột, file)] sẽ nạp; báo lỗi nếu nguồn có bảng/cột mà đích không có, hoặc hai file cùng một bảng."""
    target = _pg_tables(pg, schema)
    plan, owner = {}, {}
    for name, path in files.items():
        if not path.exists():
            raise LoadError(f"không thấy file nguồn {path}")
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as lite:
            for table in _sqlite_tables(lite):
                if table not in target:
                    raise LoadError(f"{path.name}: bảng {table} không có trong schema {schema} (thiếu migration?)")
                if table in owner:
                    raise LoadError(f"bảng {table} có ở cả {owner[table]} và {path.name}")
                cols = _sqlite_columns(lite, table)
                missing = [c for c in cols if c not in target[table]]
                if missing:
                    raise LoadError(f"{path.name}: {table} có cột {missing} mà schema {schema} không có")
                owner[table] = path.name
                plan[table] = (cols, path)
    return plan, sorted(set(target) - set(plan))


def read_sources(plan):
    """{bảng: [dòng]} của mọi bảng trong plan. Mỗi file đọc trong một giao dịch đọc: các bảng của cùng một file là cùng
    một thời điểm, kể cả khi collect đang ghi vào file thật (WAL), nên khóa ngoại giữa chúng luôn đủ."""
    out = {}
    for path in sorted({path for _, path in plan.values()}):
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as lite:
            lite.execute("BEGIN")
            for table, (cols, src) in sorted(plan.items()):
                if src == path:
                    out[table] = lite.execute(f'SELECT {", ".join(f'"{c}"' for c in cols)} FROM "{table}"').fetchall()
            lite.execute("ROLLBACK")
    return out


def _read_pg(pg, schema, table, cols):
    names = ", ".join(f'"{c}"' for c in cols)
    return [tuple(store.plain(v) for v in row) for row in pg.execute(f'SELECT {names} FROM "{schema}"."{table}"')]


def compare(pg, schema, plan, data=None):
    """{bảng: {sqlite: [số dòng, checksum], postgres: [...], match}} cho các bảng trong plan. `data`: dòng SQLite đã
    đọc (load so với đúng dữ liệu đã nạp, không đọc lại file có thể đã đổi)."""
    data = data if data is not None else read_sources(plan)
    out = {}
    for table, (cols, path) in sorted(plan.items()):
        lite = checksum(data[table])
        pgsum = checksum(_read_pg(pg, schema, table, cols))
        out[table] = dict(sqlite=list(lite), postgres=list(pgsum), match=lite == pgsum)
    return out


def identities_ok(pg, schema):
    """{bảng.cột: {max_id, next_id, ok}}: giá trị identity kế tiếp phải lớn hơn max(id) (X14). Không tiêu số nào."""
    out = {}
    for table, column in _identities(pg, schema):
        top = pg.execute(f'SELECT coalesce(max("{column}"), 0) FROM "{schema}"."{table}"').fetchone()[0]
        seq = pg.execute("SELECT pg_get_serial_sequence(%s, %s)", (f'"{schema}"."{table}"', column)).fetchone()[0]
        last, called = pg.execute(f"SELECT last_value, is_called FROM {seq}").fetchone()
        nxt = last + 1 if called else last
        out[f"{table}.{column}"] = dict(max_id=top, next_id=nxt, ok=nxt > top)
    return out


def load(url, schema, files, *, replace=False):
    import psycopg
    report = dict(schema=schema, files={k: str(v) for k, v in files.items()}, nul_cleaned=0, tables={})
    started = time.monotonic()
    with psycopg.connect(url, autocommit=True, connect_timeout=10, application_name="medireport-sqlite-to-pg") as pg:
        plan, pg_only = _plan(pg, schema, files)
        order = _fk_order(pg, schema, plan)
        data = read_sources(plan)
        with pg.transaction():
            clear = []
            for table in order:
                have = _read_pg(pg, schema, table, plan[table][0])
                if not have:
                    continue
                if replace or set(have) <= set(data[table]):  # --replace, hoặc mọi dòng đích đều có ở nguồn
                    clear.append(table)
                else:
                    raise LoadError(f"{schema}.{table} đã có {len(have)} dòng; dùng --replace để nạp lại")
            if clear:  # mọi bảng của kế hoạch cùng lúc (khóa ngoại); không CASCADE sang bảng ngoài kế hoạch
                pg.execute("TRUNCATE " + ", ".join(f'"{schema}"."{t}"' for t in order))
            for table in order:
                cols, _ = plan[table]
                names = ", ".join(f'"{c}"' for c in cols)
                with pg.cursor().copy(f'COPY "{schema}"."{table}" ({names}) FROM STDIN') as copy:
                    for row in data[table]:
                        fixed = []
                        for value in row:
                            if isinstance(value, str) and "\x00" in value:
                                report["nul_cleaned"] += value.count("\x00")
                                value = store.clean_text(value)
                            fixed.append(value)
                        copy.write_row(fixed)
            for table, column in _identities(pg, schema):  # X14: lần ghi đầu sau khi nạp không trùng id
                pg.execute(f"SELECT setval(pg_get_serial_sequence(%s, %s), "
                           f'(SELECT coalesce(max("{column}"), 0) + 1 FROM "{schema}"."{table}"), false)',
                           (f'"{schema}"."{table}"', column))
        report["tables"] = compare(pg, schema, plan, data)
        report["identities"] = identities_ok(pg, schema)
        report["postgres_only_tables"] = pg_only
    report["seconds"] = round(time.monotonic() - started, 1)
    report["ok"] = all(t["match"] for t in report["tables"].values()) and \
        all(i["ok"] for i in report["identities"].values())
    return report


def check(url, schema, files):
    import psycopg
    with psycopg.connect(url, autocommit=True, connect_timeout=10, application_name="medireport-sqlite-to-pg") as pg:
        plan, pg_only = _plan(pg, schema, files)
        report = dict(schema=schema, tables=compare(pg, schema, plan), identities=identities_ok(pg, schema),
                      postgres_only_tables=pg_only)
    report["ok"] = all(t["match"] for t in report["tables"].values()) and \
        all(i["ok"] for i in report["identities"].values())
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["load", "check"])
    parser.add_argument("schema", choices=sorted(DOMAINS))
    parser.add_argument("--data-dir", type=Path, help="thư mục thay cho data/ (ví dụ một bản sao)")
    parser.add_argument("--replace", action="store_true", help="xóa các bảng sẽ nạp của miền trước khi nạp")
    parser.add_argument("--url-env", default="MEDIREPORT_DATABASE_URL", help="tên biến chứa chuỗi kết nối")
    args = parser.parse_args(argv)
    url = store.database_url(args.url_env)
    try:
        files = sources(args.schema, args.data_dir)
        report = load(url, args.schema, files, replace=args.replace) if args.action == "load" \
            else check(url, args.schema, files)
    except LoadError as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # lỗi PostgreSQL (khóa ngoại, kiểu dữ liệu...): giao dịch đã hủy, đích không đổi
        if type(exc).__module__.startswith("psycopg"):
            print(f"STOP: {type(exc).__name__}: {str(exc).strip()} (không nạp gì)", file=sys.stderr)
            return 1
        raise
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
