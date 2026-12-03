"""Chạy migration PostgreSQL (giai đoạn C, X8): migrations/postgres/NNNN_*.sql theo thứ tự số, mỗi file một giao dịch.

    python -X utf8 -B src/migrate.py status     # file nào đã chạy, file nào chờ; báo file đã chạy mà bị sửa
    python -X utf8 -B src/migrate.py apply      # chạy các file chờ

Chuỗi kết nối: MEDIREPORT_DATABASE_URL (.env), hoặc --url-env TÊN_BIẾN. Không in chuỗi kết nối.
Bảng public.schema_version ghi số, tên và SHA-256 từng file đã chạy. File đã chạy thì không sửa: thay đổi tiếp theo là
một file số mới. Database phải tạo với locale C.UTF-8 (X18), nếu không thì dừng trước khi tạo gì."""
import argparse
import hashlib
import re
import sys
from pathlib import Path

import store

MIGRATIONS = store.ROOT / "migrations" / "postgres"
NAME = re.compile(r"(\d{4})_[a-z0-9_]+\.sql")


class MigrationError(RuntimeError):
    pass


def files(folder=MIGRATIONS):
    """[(số, tên file, nội dung, sha256)] theo thứ tự số. Số trùng hoặc tên sai mẫu là lỗi."""
    found = []
    for path in sorted(folder.glob("*.sql")):
        match = NAME.fullmatch(path.name)
        if not match:
            raise MigrationError(f"tên file migration sai mẫu NNNN_ten.sql: {path.name}")
        text = path.read_text(encoding="utf-8")
        found.append((int(match.group(1)), path.name, text, hashlib.sha256(text.encode("utf-8")).hexdigest()))
    numbers = [n for n, *_ in found]
    if len(numbers) != len(set(numbers)):
        raise MigrationError("hai file migration trùng số")
    return found


def _connect(url):
    import psycopg
    return psycopg.connect(url, autocommit=True, connect_timeout=10, application_name="medireport-migrate")


def check_collation(conn):
    """Thứ tự chữ phải giống SQLite (so theo byte): 'B' < 'a' và 'Z' < 'a' chỉ đúng với collation C (X18)."""
    ok = conn.execute("SELECT 'B' < 'a' AND 'Z' < 'a' AND 'a' < 'b'").fetchone()[0]
    if not ok:
        raise MigrationError("database không dùng collation C.UTF-8 (X18): tạo lại với "
                             "--locale-provider=builtin --locale=C.UTF-8, xem deploy/postgres/docker-compose.yml")


def applied(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS public.schema_version (version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
                 "sha256 TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    return {v: (name, sha) for v, name, sha in conn.execute("SELECT version, name, sha256 FROM public.schema_version")}


def status(url, folder=MIGRATIONS):
    """{"applied": [...], "pending": [...], "changed": [...]} theo tên file."""
    with _connect(url) as conn:
        done = applied(conn)
    plan = files(folder)
    return dict(applied=[name for n, name, _, _ in plan if n in done],
                pending=[name for n, name, _, _ in plan if n not in done],
                changed=[name for n, name, _, sha in plan if n in done and done[n][1] != sha])


def apply(url, folder=MIGRATIONS):
    """Chạy các file chờ; trả về tên các file đã chạy lần này. Dừng nếu file đã chạy bị sửa."""
    plan = files(folder)
    ran = []
    with _connect(url) as conn:
        check_collation(conn)
        done = applied(conn)
        changed = [name for n, name, _, sha in plan if n in done and done[n][1] != sha]
        if changed:
            raise MigrationError(f"file migration đã chạy bị sửa: {', '.join(changed)}; hãy thêm file số mới")
        if done and max(done) > max((n for n, *_ in plan), default=0):
            raise MigrationError("database có migration mới hơn mã hiện tại")
        for number, name, text, sha in plan:
            if number in done:
                continue
            with conn.transaction():
                conn.execute(text)
                conn.execute("INSERT INTO public.schema_version (version, name, sha256) VALUES (%s, %s, %s)",
                             (number, name, sha))
            ran.append(name)
    return ran


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["status", "apply"])
    parser.add_argument("--url-env", default="MEDIREPORT_DATABASE_URL", help="tên biến chứa chuỗi kết nối")
    args = parser.parse_args(argv)
    url = store.database_url(args.url_env)
    try:
        if args.action == "status":
            result = status(url)
            for key in ("applied", "pending", "changed"):
                print(f"{key}: {', '.join(result[key]) or '-'}")
            return 1 if result["changed"] else 0
        ran = apply(url)
        print(f"applied: {', '.join(ran) or 'nothing (up to date)'}")
        return 0
    except MigrationError as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
