"""Danh mục phạm vi (scope) và chiều thông tin (giai đoạn B, docs/PostgreSQL Migration Plan 2026-12-03.md).

Đây là nơi duy nhất khai báo mã và tên tiếng Việt của scope và chiều. Báo cáo, Kite và dashboard lấy tên từ đây
thay vì tự khai báo lại. Các bảng `scopes`, `dimensions`, `scope_dimensions` trong collection.sqlite3 được nạp
từ danh mục này mỗi lần `collect.connect`. Khi chuyển sang PostgreSQL (giai đoạn D), `sightings.scope` tham chiếu
`scopes(id)`.

Thêm scope mới: thêm một dòng vào SCOPES, ghi chiều của nó vào SCOPE_DIMENSIONS, rồi thêm tuyến trong sources.json.
Câu hỏi của Jev và Luna cho từng scope vẫn nằm ở jev.py và screen.py; đổi chúng phải qua cổng bench.py."""
import json

# (mã, tên tiếng Việt, có vào báo cáo). `unassigned`: tuyến thu thập chưa gán phạm vi, không lên báo cáo.
SCOPES = (
    ("confinement", "Ở cữ", True),
    ("postpartum_care", "Chăm sóc sau sinh", True),
    ("unassigned", "Chưa gán phạm vi", False),
)

# (mã, tên tiếng Việt) theo thứ tự hiển thị trong báo cáo và dashboard.
DIMENSIONS = (
    ("services", "Dịch vụ mới"),
    ("demand", "Nhu cầu khách hàng"),
    ("products", "Sản phẩm & công nghệ"),
    ("market", "Thị trường & chuyên môn"),
    # 09/12/2026 (chủ dự án): nghiên cứu y khoa và bài kể trải nghiệm dùng dịch vụ, nhãn golden `out`
    ("other", "Khác (nghiên cứu, trải nghiệm)"),
)

# Chiều áp dụng cho từng scope báo cáo. Hiện hai scope dùng chung bốn chiều.
SCOPE_DIMENSIONS = {
    "confinement": tuple(code for code, _ in DIMENSIONS),
    "postpartum_care": tuple(code for code, _ in DIMENSIONS),
}

# Thị trường của mỗi scope: None = mọi thị trường có tuyến trong sources.json.
SCOPE_COUNTRIES = {}


def scope_names(reported_only=True):
    """{mã: tên} theo thứ tự khai báo; mặc định chỉ các scope lên báo cáo."""
    return {code: name for code, name, reported in SCOPES if reported or not reported_only}


def dimension_names():
    """{mã: tên} theo thứ tự hiển thị."""
    return dict(DIMENSIONS)


def scope_codes(reported_only=False):
    return tuple(scope_names(reported_only))


SCHEMA = """
    CREATE TABLE IF NOT EXISTS scopes (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, countries TEXT, reported INTEGER NOT NULL, position INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS dimensions (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, position INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS scope_dimensions (
        scope_id TEXT NOT NULL REFERENCES scopes(id), dimension_id TEXT NOT NULL REFERENCES dimensions(id),
        PRIMARY KEY(scope_id, dimension_id)
    );
"""


def sync(db):
    """Tạo các bảng danh mục (nếu chưa có) và ghi danh mục hiện tại vào. Chạy lại bao nhiêu lần cũng cho cùng kết quả.
    Không xóa scope cũ: dữ liệu thu thập có thể còn tham chiếu nó (đổi tên thì sửa SCOPES, không đổi mã).
    Chỉ ghi khi danh mục khác với bảng: mở DB không làm đổi file (bộ đệm dashboard dựa vào thời gian sửa file)."""
    import store
    store.ensure_schema(db, SCHEMA)  # PostgreSQL: migrations/postgres/0002_collection.sql
    scopes = [(code, name, json.dumps(SCOPE_COUNTRIES[code]) if code in SCOPE_COUNTRIES else None, int(reported), i)
              for i, (code, name, reported) in enumerate(SCOPES)]
    dimensions = [(code, name, i) for i, (code, name) in enumerate(DIMENSIONS)]
    links = {(s, d) for s, dims in SCOPE_DIMENSIONS.items() for d in dims}
    have_scopes = {tuple(r) for r in db.execute("SELECT id, name, countries, reported, position FROM scopes")}
    have_dimensions = {tuple(r) for r in db.execute("SELECT id, name, position FROM dimensions")}
    have_links = {tuple(r) for r in db.execute("SELECT scope_id, dimension_id FROM scope_dimensions")}
    if set(scopes) <= have_scopes and set(dimensions) <= have_dimensions and links == have_links:
        return False
    with db:
        db.executemany("INSERT INTO scopes (id, name, countries, reported, position) VALUES (?, ?, ?, ?, ?) "
                       "ON CONFLICT(id) DO UPDATE SET name=excluded.name, countries=excluded.countries, "
                       "reported=excluded.reported, position=excluded.position", scopes)
        db.executemany("INSERT INTO dimensions (id, name, position) VALUES (?, ?, ?) "
                       "ON CONFLICT(id) DO UPDATE SET name=excluded.name, position=excluded.position", dimensions)
        db.executemany("DELETE FROM scope_dimensions WHERE scope_id=? AND dimension_id=?", sorted(have_links - links))
        db.executemany("INSERT INTO scope_dimensions (scope_id, dimension_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                       sorted(links - have_links))
    return True
