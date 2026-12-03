"""Fixture dùng chung: database PostgreSQL tạm cho test hai backend (giai đoạn C)."""
import os
import uuid

import pytest

import store


def _test_url():
    try:
        return store.database_url("MEDIREPORT_TEST_DATABASE_URL")
    except RuntimeError:
        return None


@pytest.fixture(scope="session")
def pg_url():
    """URL của một database tạm (collation C.UTF-8, đã chạy migration); xóa khi xong."""
    url = _test_url()
    try:
        import psycopg
        from psycopg.conninfo import make_conninfo
    except ImportError:
        psycopg = None
    if not url or psycopg is None:
        if os.environ.get("MEDIREPORT_REQUIRE_PG") == "1":
            pytest.fail("MEDIREPORT_REQUIRE_PG=1 nhưng thiếu psycopg hoặc MEDIREPORT_TEST_DATABASE_URL")
        pytest.skip("không có PostgreSQL để test (MEDIREPORT_TEST_DATABASE_URL)")
    name = f"medireport_test_{uuid.uuid4().hex[:12]}"
    try:
        admin = psycopg.connect(url, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        if os.environ.get("MEDIREPORT_REQUIRE_PG") == "1":
            raise
        pytest.skip("không kết nối được PostgreSQL test (container đang tắt?)")
    with admin:
        admin.execute(f'CREATE DATABASE "{name}" TEMPLATE template0 ENCODING UTF8 '
                      "LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8' LOCALE 'C.UTF-8'")
    test_url = make_conninfo(url, dbname=name)
    try:
        import migrate
        migrate.apply(test_url)
        yield test_url
    finally:
        with psycopg.connect(url, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
